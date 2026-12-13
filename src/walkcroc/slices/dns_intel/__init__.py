"""DNS intel slice: DMARC report mailboxes and MX providers."""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable, Iterator

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult

_MAILTO_RE = re.compile(
    r"mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", re.I
)


def _resolve(base_url: str, name: str, rtype: str, timeout: int = 20) -> list[str]:
    if urllib.parse.urlparse(base_url).scheme not in ("http", "https"):
        msg = f"refusing non-http DNS endpoint: {base_url}"
        raise ValueError(msg)
    with httpx.Client(timeout=timeout) as client:
        resp = client.get(
            base_url,
            params={"name": name, "type": rtype},
            headers={"User-Agent": "Mozilla/5.0 (lead-research)"},
        )
        resp.raise_for_status()
        data = resp.json()
    return [a.get("data", "") for a in data.get("Answer", [])]


def _dmarc_section(
    ctx: SliceContext, result: SliceResult, domain: str, base_url: str
) -> None:
    dmarc_src = f"{base_url}?name=_dmarc.{domain}&type=TXT"
    try:
        for txt in _resolve(base_url, f"_dmarc.{domain}", "TXT"):
            for em in _MAILTO_RE.findall(txt):
                if ctx.deposit_email(em, dmarc_src):
                    result.emails += 1
                else:
                    result.skipped += 1
    except Exception as e:
        result.errors += 1
        ctx.log_failure("dns", dmarc_src, f"{type(e).__name__}: {e}", domain=domain)


def _mx_section(
    ctx: SliceContext, result: SliceResult, domain: str, base_url: str
) -> None:
    mx_src = f"{base_url}?name={domain}&type=MX"
    try:
        for mx in _resolve(base_url, domain, "MX"):
            parts = mx.split()
            host = parts[-1].rstrip(".") if parts else ""
            if host:
                ctx.graph.add_edge(
                    "domain", domain, "mail_hosted_by", "domain", host, mx_src
                )
                result.pages += 1
    except Exception as e:
        result.errors += 1
        ctx.log_failure("dns", mx_src, f"{type(e).__name__}: {e}", domain=domain)


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    base_url = getattr(ctx.config, "dns_base_url", "https://dns.google/resolve")
    for domain in sorted(ctx.seeds):
        if ctx.stop.is_set():
            break
        ctx.graph.upsert_node("domain", domain, {})
        _dmarc_section(ctx, result, domain, base_url)
        _mx_section(ctx, result, domain, base_url)
    return result


def quanta(
    ctx: SliceContext, domains: list[str] | None = None
) -> Iterator[tuple[str, Callable[[], SliceResult]]]:
    base_url = getattr(ctx.config, "dns_base_url", "https://dns.google/resolve")
    for domain in sorted(domains or ctx.seeds):
        yield "dns", (lambda d=domain: _one(ctx, d, base_url))


def _one(ctx: SliceContext, domain: str, base_url: str) -> SliceResult:
    result = SliceResult()
    if ctx.stop.is_set():
        return result
    ctx.graph.upsert_node("domain", domain, {})
    _dmarc_section(ctx, result, domain, base_url)
    _mx_section(ctx, result, domain, base_url)
    return result
