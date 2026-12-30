"""ATS intel slice: public Greenhouse/Lever board probe tagged onto domains."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult

_BOARDS = (
    ("greenhouse", "https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"),
    ("lever", "https://api.lever.co/v0/postings/{slug}"),
)


def _slug(domain: str) -> str:
    root = domain.removeprefix("www.").split(".")[0]
    return re.sub(r"[^a-z0-9]", "", root.lower())


def _probe(client: httpx.Client, slug: str) -> tuple[str, int, list[str]] | None:
    for name, tmpl in _BOARDS:
        url = tmpl.format(slug=slug)
        params = {"content": "false"} if name == "greenhouse" else None
        resp = client.get(url, params=params)
        if resp.status_code == 404:
            continue
        resp.raise_for_status()
        data = cast(Any, resp.json())
        jobs = data.get("jobs") if isinstance(data, dict) else data
        if not isinstance(jobs, list):
            continue
        depts: set[str] = set()
        for job in jobs:
            if not isinstance(job, dict):
                continue
            dept = job.get("departments") or job.get("categories") or {}
            label = ""
            if isinstance(dept, list) and dept and isinstance(dept[0], dict):
                label = str(dept[0].get("name") or "")
            elif isinstance(dept, dict):
                label = str(dept.get("name") or "")
            label = label or str(job.get("team") or job.get("department") or "")
            if label:
                depts.add(label)
        return name, len(jobs), sorted(depts)[:10]
    return None


def _one(ctx: SliceContext, domain: str) -> SliceResult:
    result = SliceResult()
    if ctx.stop.is_set():
        return result
    slug = _slug(domain)
    if len(slug) < 3:
        result.skipped += 1
        return result
    try:
        with httpx.Client(timeout=20) as client:
            found = _probe(client, slug)
    except Exception as e:
        result.errors += 1
        ctx.log_failure("ats", f"ats:{slug}", f"{type(e).__name__}: {e}", domain=domain)
        return result
    if found is None:
        result.skipped += 1
        return result
    provider, count, depts = found
    ctx.graph.upsert_node(
        "domain",
        domain,
        {
            "ats_provider": provider,
            "ats_jobs_count": count,
            "ats_departments": depts,
            "ats_checked_at": int(time.time()),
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
        yield "ats", (lambda d=domain: _one(ctx, d))
