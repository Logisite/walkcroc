"""Re-rank slice: bounded score from stage/ATS props already in the graph."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

from walkcroc.kernel.context import SliceContext, SliceResult


def _score(props: dict[str, Any]) -> tuple[float, str]:
    formd_hits = int(props.get("formd_hits") or 0)
    jobs = int(props.get("ats_jobs_count") or 0)
    depts = props.get("ats_departments")
    dept_count = len(depts) if isinstance(depts, list) else 0
    score = min(formd_hits, 20) * 2.0 + min(jobs, 50) * 0.5 + min(dept_count, 10)
    if props.get("funding_signal") == "formd" and formd_hits >= 10:
        band = "funded-high"
    elif formd_hits or jobs:
        band = "funded"
    else:
        band = "unknown"
    return round(float(score), 3), band


def _one(ctx: SliceContext, domain: str) -> SliceResult:
    result = SliceResult()
    if ctx.stop.is_set():
        return result
    resolved = ctx.graph.resolve(domain, kind="domain")
    if resolved is None:
        result.skipped += 1
        return result
    score, band = _score(resolved[3])
    ctx.graph.upsert_node(
        "domain",
        domain,
        {
            "rerank_score": score,
            "rerank_band": band,
            "rerank_at": int(time.time()),
        },
    )
    result.pages += 1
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
        yield "rerank", (lambda d=domain: _one(ctx, d))
