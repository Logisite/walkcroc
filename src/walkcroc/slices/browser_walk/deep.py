"""Whole-site browser BFS and drain mini-walks."""

from __future__ import annotations

import os
import random
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from walkcroc.slices.browser_walk.render import BrowserLike, ContextLike
from walkcroc.slices.browser_walk.visit import priority_candidates, visit_page

_SKIP_PREFIXES = (
    "/cdn-cgi/",
    "/wp-admin/",
    "/wp-login",
    "/cart",
    "/checkout",
    "/login",
    "/signup",
    "/register",
    "/account",
)


def _on_domain(url: str, dom_host: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host == dom_host or host.endswith("." + dom_host)


def _next_url(queue: list[str], seen: set[str], dom_host: str) -> str | None:
    while queue:
        url = queue.pop(0)
        path = urlparse(url).path or "/"
        if url in seen or any(path.startswith(p) for p in _SKIP_PREFIXES):
            continue
        if not _on_domain(url, dom_host):
            continue
        return url
    return None


def _step(
    ctx: ContextLike,
    url: str,
    domain: str,
    dom_host: str,
    seen: set[str],
    queue: list[str],
    rng: random.Random,
    capture_dir: Path | None = None,
    settle_ms: float = 4000,
    scroll_steps: int = 6,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "domain": domain,
        "url": url,
        "ts": time.time(),
        "attempts": 0,
        "errors": [],
    }
    links = visit_page(ctx, url, rec, rng, capture_dir, settle_ms, scroll_steps)
    rec["ts"] = time.time()
    if rec.get("errors") and "emails" not in rec:
        rec["error"] = rec["errors"][-1]
    for href in priority_candidates(links, dom_host, seen):
        if href not in queue:
            queue.append(href)
    return rec


def deep_walk(
    browser: BrowserLike,
    domain: str,
    max_pages: int,
    budget_seconds: int,
    stop_fn: Callable[[], bool] | None = None,
    start_url: str | None = None,
    seed: int | None = None,
    capture_dir: Path | None = None,
    settle_ms: float = 4000,
    scroll_steps: int = 6,
) -> list[dict[str, Any]]:
    rng = random.Random(seed if seed is not None else os.getpid())
    recs: list[dict[str, Any]] = []
    dom_host = domain.split(":")[0].lower()
    dstart = time.time()
    ctx = browser.new_context()
    seen: set[str] = set()
    queue = [start_url or f"https://{domain}/"]
    try:
        while len(recs) < max_pages and (time.time() - dstart) < budget_seconds:
            if stop_fn is not None and stop_fn():
                break
            url = _next_url(queue, seen, dom_host)
            if url is None:
                break
            seen.add(url)
            recs.append(
                _step(
                    ctx,
                    url,
                    domain,
                    dom_host,
                    seen,
                    queue,
                    rng,
                    capture_dir,
                    settle_ms,
                    scroll_steps,
                )
            )
    finally:
        ctx.close()
    return recs
