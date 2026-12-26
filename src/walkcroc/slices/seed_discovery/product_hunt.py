"""Product Hunt official API v2 driven adapter: tokened, bounded, provenance."""

from __future__ import annotations

from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.seed_discovery.register import register_candidates

_QUERY = """
query RecentLaunches($first: Int!, $order: PostsOrder) {
  posts(first: $first, order: $order) {
    edges { node { name website url votesCount createdAt } }
  }
}
"""


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    cfg = ctx.config
    token = str(getattr(cfg, "seeds_product_hunt_token", "") or "")
    base = str(
        getattr(
            cfg,
            "seeds_product_hunt_base_url",
            "https://api.producthunt.com/v2/api/graphql",
        )
    ).rstrip("/")
    if not token:
        with (ctx.out_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(
                '{"event":"seed.source_unavailable","via":"product_hunt",'
                '"reason":"missing_token"}\n'
            )
        return result
    try:
        with httpx.Client(
            timeout=25,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        ) as client:
            resp = client.post(
                base,
                json={
                    "query": _QUERY,
                    "variables": {
                        "first": int(getattr(cfg, "seeds_product_hunt_max", 50)),
                        "order": str(
                            getattr(cfg, "seeds_product_hunt_order", "RANKING")
                        ),
                    },
                },
            )
            resp.raise_for_status()
            data = cast(dict[str, Any], resp.json())
    except Exception as e:
        result.errors += 1
        ctx.log_failure("seeds:product_hunt", base, f"{type(e).__name__}: {e}")
        return result
    posts = cast(dict[str, Any], data.get("data") or {}).get("posts") or {}
    websites: list[str] = []
    provenance: dict[str, str] = {}
    for edge in cast(list[dict[str, Any]], posts.get("edges") or []):
        node = cast(dict[str, Any], edge.get("node") or {})
        website = node.get("website")
        if isinstance(website, str) and website.strip():
            websites.append(website.strip())
            provenance[website.strip()] = str(node.get("url") or base)
    registered = register_candidates(
        ctx,
        websites,
        via="product_hunt",
        source_url=base,
        max_total=int(getattr(cfg, "seeds_max_per_source_per_cycle", 100)),
        validate=bool(getattr(cfg, "seeds_validate", True)),
    )
    result.pages += len(websites)
    result.emails += registered
    return result
