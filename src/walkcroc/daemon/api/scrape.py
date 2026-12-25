"""Ad-hoc scrape: static fetch first, rendered visit only when thin.

SSRF limit: hostnames are resolved and every resolved address is checked
before fetching or rendering, and the post-redirect final URL is checked
again. httpx and the browser then resolve again on their own, so a
rebinding race between the check and the connect is not pinned; closing
that needs DNS pinning in the transports, which is out of scope here.
"""

from __future__ import annotations

import ipaddress
import socket
from concurrent import futures
from contextlib import suppress
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from walkcroc.daemon import lifecycle
from walkcroc.daemon.api.live import event_log_path
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.fetch import Fetcher, extract_document

if TYPE_CHECKING:
    from walkcroc.daemon.api.live import DaemonState


def _blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, allow: bool) -> bool:
    mapped = ip.ipv4_mapped if isinstance(ip, ipaddress.IPv6Address) else None
    addr = mapped or ip
    if addr.is_link_local or addr.is_multicast or addr.is_unspecified:
        return True
    if allow:
        return False
    # is_site_local exists only on IPv6Address (fec0::/10, not is_private)
    site_local = bool(getattr(addr, "is_site_local", False))
    return bool(addr.is_loopback or addr.is_private or addr.is_reserved or site_local)


def blocked_reason(url: str, allow_private: bool) -> str | None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return "unsupported_scheme"
    host = parsed.hostname
    if not host:
        return "missing_host"
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        ip = ipaddress.ip_address(host)
        return "blocked_target" if _blocked_ip(ip, allow_private) else None
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError, OSError):
        return None
    for info in infos:
        raw = str(info[4][0])
        try:
            ip = ipaddress.ip_address(raw)
        except ValueError:
            continue
        if _blocked_ip(ip, allow_private):
            return "blocked_target"
    return None


def _is_thin(text: str, links: list[str], emails: list[str]) -> bool:
    return len(text.strip()) < 300 and len(links) < 3 and not emails


def _empty(url: str, error: str) -> dict[str, Any]:
    return {
        "url": url,
        "final_url": url,
        "status": None,
        "title": "",
        "text": "",
        "links": [],
        "emails": [],
        "error": error,
    }


def _log(state: DaemonState, name: str, fields: dict[str, Any]) -> None:
    lifecycle.append_event(event_log_path(state.state_dir), name, fields)


def _render(state: DaemonState, cfg: CrawlConfig, url: str) -> dict[str, Any]:
    from walkcroc.slices.browser_walk import open_browser, scrape_page

    cm = open_browser(block_webgl=bool(cfg.block_webgl))
    browser = cm.__enter__()
    try:
        return scrape_page(
            browser,
            url,
            settle_ms=float(cfg.browser_settle_ms),
            scroll_steps=int(cfg.browser_scroll_steps),
        )
    finally:
        with suppress(Exception):
            cm.__exit__(None, None, None)


def _render_bounded(
    state: DaemonState, cfg: CrawlConfig, url: str, timeout: float
) -> dict[str, Any]:
    pool = futures.ThreadPoolExecutor(max_workers=1)
    future = pool.submit(_render, state, cfg, url)
    try:
        return future.result(timeout=timeout)
    except futures.TimeoutError:
        future.cancel()
        msg = "scrape render timed out"
        raise TimeoutError(msg) from None
    finally:
        # do not wait on a stuck render: the caller already timed out, and
        # the worker's own page timeouts bound how long the thread can linger
        pool.shutdown(wait=False, cancel_futures=True)


def scrape_payload(state: DaemonState, url: str) -> tuple[dict[str, Any], int]:
    cfg = state.crawl_config or CrawlConfig(out_dir=state.out_dir)
    timeout = max(1.0, float(cfg.scrape_timeout_seconds))
    allow = bool(cfg.scrape_allow_private)
    reason = blocked_reason(url, allow)
    if reason:
        _log(state, "browser.scrape_failed", {"url": url, "error": reason})
        return _empty(url, reason), 403
    host = (urlparse(url).hostname or "").lower()
    fetch_cfg = replace(cfg, timeout_seconds=min(float(cfg.timeout_seconds), timeout))
    try:
        res = Fetcher(fetch_cfg).fetch(url)
    except Exception as e:
        _log(
            state,
            "browser.scrape_failed",
            {"url": url, "error": f"{type(e).__name__}: {e}"[:300]},
        )
        return _empty(url, "fetch_failed"), 502
    final_url = res.final_url or url
    final_reason = blocked_reason(final_url, allow)
    if final_reason:
        _log(state, "browser.scrape_failed", {"url": url, "error": final_reason})
        return _empty(url, final_reason), 403
    extraction = extract_document(
        res.content_type,
        res.body or res.text.encode("utf-8", "ignore"),
        host,
        base_url=final_url,
        max_pdf_pages=int(cfg.pdf_max_pages),
    )
    payload: dict[str, Any] = {
        "url": url,
        "final_url": final_url,
        "status": res.status,
        "title": extraction.title,
        "text": extraction.text,
        "links": extraction.links,
        "emails": extraction.emails_only(),
        "rendered": False,
    }
    if _is_thin(extraction.text, extraction.links, extraction.emails_only()):
        payload = _maybe_render(state, cfg, url, final_url, payload, timeout)
    if payload.get("error"):
        _log(state, "browser.scrape_failed", {"url": url, "error": payload["error"]})
        return payload, 502
    _log(
        state,
        "browser.scrape",
        {"url": url, "status": payload.get("status"), "rendered": payload["rendered"]},
    )
    return payload, 200


def _maybe_render(
    state: DaemonState,
    cfg: CrawlConfig,
    url: str,
    final_url: str,
    payload: dict[str, Any],
    timeout: float,
) -> dict[str, Any]:
    from walkcroc.slices.browser_walk import browser_ready

    if not browser_ready():
        return payload
    try:
        rendered = _render_bounded(state, cfg, final_url, timeout)
    except Exception as e:
        payload["error"] = f"render_failed: {type(e).__name__}: {e}"[:300]
        return payload
    if blocked_reason(str(rendered.get("final_url") or ""), cfg.scrape_allow_private):
        payload["error"] = "blocked_target"
        return payload
    rendered["url"] = url
    rendered["rendered"] = True
    return rendered
