"""Stage intel slice: SEC Form D funding signal tagged onto domain nodes."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult


def _slug(domain: str) -> str:
    root = domain.removeprefix("www.").split(".")[0]
    return re.sub(r"[^a-z0-9]", "", root.lower())


def _one(ctx: SliceContext, domain: str) -> SliceResult:
    result = SliceResult()
    if ctx.stop.is_set():
        return result
    cfg = ctx.config
    base = str(
        getattr(cfg, "seeds_formd_base_url", "https://efts.sec.gov/LATEST/search-index")
    ).rstrip("/")
    ua = str(getattr(cfg, "seeds_formd_user_agent", "") or "")
    slug = _slug(domain)
    src = f"{base}?q={slug}&forms=D"
    if not ua:
        result.errors += 1
        ctx.log_failure("stage", src, "missing_user_agent", domain=domain)
        return result
    try:
        with httpx.Client(timeout=25, headers={"User-Agent": ua}) as client:
            resp = client.get(base, params={"q": f'"{slug}"', "forms": "D"})
            resp.raise_for_status()
            data = cast(dict[str, Any], resp.json())
    except Exception as e:
        result.errors += 1
        ctx.log_failure("stage", src, f"{type(e).__name__}: {e}", domain=domain)
        return result
    hits = cast(dict[str, Any], data.get("hits") or {}).get("hits") or []
    names: list[str] = []
    for hit in cast(list[dict[str, Any]], hits):
        source = cast(dict[str, Any], hit.get("_source") or {})
        names.extend(
            str(name) for name in cast(list[str], source.get("display_names") or [])
        )
    props: dict[str, Any] = {
        "formd_hits": len(hits),
        "formd_names": names[:5],
        "funding_signal": "formd" if hits else "unknown",
        "stage_source": src,
        "stage_checked_at": int(time.time()),
    }
    ctx.graph.upsert_node("domain", domain, props)
    result.pages += 1
    if hits:
        result.emails += 1
    return result


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    for domain in sorted(ctx.seeds):
        if ctx.stop.is_set():
            break
        one = _one(ctx, domain)
        result.pages += one.pages
        result.emails += one.emails
        result.errors += one.errors
        result.skipped += one.skipped
    return result


def quanta(
    ctx: SliceContext, domains: list[str] | None = None
) -> Iterator[tuple[str, Callable[[], SliceResult]]]:
    for domain in sorted(domains or ctx.seeds):
        yield "stage", (lambda d=domain: _one(ctx, d))
