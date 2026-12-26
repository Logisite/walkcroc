"""Certificate-transparency driven adapter: issued.live feed primary.

Measured: crt.sh returns 502 during Sectigo's 2026 rebuild;
issued.live/api/feed is free, keyless, and streams certificates logged
in a rolling 30-minute window (50 certs -> ~22 registrable domains,
mostly cloud/TLD spam). Validation in register_candidates is required
for this source so noise never enters the frontier.
"""

from __future__ import annotations

from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.seed_discovery.register import register_candidates


def feed_names(ctx: SliceContext, result: SliceResult) -> list[str]:
    cfg = ctx.config
    base = str(
        getattr(cfg, "seeds_ct_base_url", "https://issued.live/api/feed")
    ).rstrip("/")
    if not base.startswith(("http://", "https://")):
        msg = f"refusing non-http CT endpoint: {base}"
        raise ValueError(msg)
    try:
        with httpx.Client(timeout=25) as client:
            resp = client.get(base)
            resp.raise_for_status()
            data = cast(dict[str, Any], resp.json())
    except Exception as e:
        result.errors += 1
        ctx.log_failure("seeds:ct_feed", base, f"{type(e).__name__}: {e}")
        return []
    return [
        str(c.get("name") or "")
        for c in cast(list[dict[str, Any]], data.get("certificates") or [])
        if c.get("name")
    ]


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    cfg = ctx.config
    base = str(getattr(cfg, "seeds_ct_base_url", "https://issued.live/api/feed"))
    names = feed_names(ctx, result)
    accepted = register_candidates(
        ctx,
        names,
        via="ct_feed",
        source_url=base,
        max_total=int(getattr(cfg, "seeds_max_per_source_per_cycle", 100)),
        validate=bool(getattr(cfg, "seeds_ct_validate", True)),
    )
    result.pages += len(names)
    result.emails += accepted
    return result
