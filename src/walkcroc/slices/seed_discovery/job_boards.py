"""Public job-board driven adapter: Greenhouse/Ashby providers.

Measured: boards do not enumerate slugs, so this source is a qualifier
for candidate domains from other sources plus an operator-configured
slug list. A live board with recent postings signals an operating
company. Provenance carries the board API URL.
"""

from __future__ import annotations

import json
import time
from typing import Any, cast
from urllib.parse import urlparse

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.scheduling.domains import registrable_domain


def _board_site(
    ctx: SliceContext, provider: str, slug: str, result: SliceResult
) -> str | None:
    if provider == "greenhouse":
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
    elif provider == "ashby":
        url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    else:
        return None
    try:
        with httpx.Client(timeout=15) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = cast(dict[str, Any], resp.json())
    except Exception as e:
        result.errors += 1
        ctx.log_failure("seeds:job_boards", url, f"{type(e).__name__}: {e}")
        return None
    jobs = cast(list[dict[str, Any]], data.get("jobs") or [])
    for job in jobs[:10]:
        link = str(job.get("absolute_url") or "")
        host = (urlparse(link).hostname or "").lower()
        if host and not host.endswith((".greenhouse.io", ".ashbyhq.com")):
            return registrable_domain(host)
    return None


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    cfg = ctx.config
    slugs = list(getattr(cfg, "seeds_job_board_slugs", []) or [])
    cap = int(getattr(cfg, "seeds_job_board_max_per_cycle", 50))
    for raw in slugs[:cap]:
        if ctx.stop.is_set():
            break
        provider, _, slug = raw.partition(":")
        if not slug or provider not in ("greenhouse", "ashby"):
            continue
        domain = _board_site(ctx, provider, slug, result)
        if domain and not ctx.frontier.known_domain(domain):
            ctx.frontier.register_domains([domain])
            ctx.graph.add_edge(
                "domain",
                "job_boards",
                "discovered_via",
                "domain",
                domain,
                f"{provider}:{slug}",
            )
            entry = {
                "ts": time.time(),
                "event": "seed.discovered",
                "domain": domain,
                "via": "job_boards",
                "source": f"{provider}:{slug}",
            }
            with (ctx.out_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
            result.emails += 1
    return result
