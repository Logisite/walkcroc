"""HTTP quanta: one domain walk per quantum, deepen as later quanta."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass, field
from typing import cast

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.fetch.fetcher import Fetcher
from walkcroc.kernel.fetch.robots import RobotsCache
from walkcroc.slices.http_walk.walk import DomainSummary, crawl_domain


@dataclass
class HttpSession:
    fetcher: Fetcher
    robots: RobotsCache
    priority_re: re.Pattern[str]
    cc_cache: dict[str, list[str]] = field(default_factory=dict)


def open_session(ctx: SliceContext) -> HttpSession:
    cfg = ctx.config
    return HttpSession(
        fetcher=Fetcher(cfg),
        robots=RobotsCache(cfg.user_agent),
        priority_re=re.compile(cfg.follow_priority_re),
    )


def summary_result(
    ctx: SliceContext, summary: DomainSummary, domain: str
) -> SliceResult:
    result = SliceResult()
    if summary.skipped_done:
        result.skipped += 1
        return result
    result.pages += summary.pages
    result.emails += summary.deposited
    result.errors += summary.failed
    result.skipped += summary.browser_queued + summary.blocked_robots
    if summary.pages == 0 and summary.failed:
        ctx.log_failure("http", domain, "no pages fetched", domain=domain)
    return result


def run_one_domain(
    ctx: SliceContext, session: HttpSession, domain: str, deepen: bool
) -> SliceResult:
    cfg = ctx.config
    with (ctx.out_dir / "http_results.jsonl").open("a", encoding="utf-8") as fh:
        summary = crawl_domain(
            ctx,
            session.fetcher,
            session.robots,
            domain,
            max_pages=cfg.deepen_max_pages if deepen else cfg.max_pages_per_domain,
            max_depth=cfg.deepen_max_depth if deepen else cfg.max_depth,
            budget_seconds=cfg.domain_time_budget,
            priority_re=session.priority_re,
            fh=fh,
            cc_cache=session.cc_cache,
            with_commoncrawl=cfg.with_commoncrawl,
        )
    return summary_result(ctx, summary, domain)


def quanta(
    ctx: SliceContext,
) -> Iterator[tuple[str, Callable[[], SliceResult]]]:
    cfg = ctx.config
    ctx.frontier.register_domains(list(ctx.seeds))
    domains = ctx.frontier.pending_domains(limit=cfg.max_domains_per_cycle)
    if not domains:
        return
    domains = [d for d in domains if not _quarantined(ctx, d)]
    session = open_session(ctx)
    for domain in domains:
        yield "http", (lambda d=domain: run_one_domain(ctx, session, d, deepen=False))
    if cfg.deepen_pass and not ctx.stop.is_set():
        for domain in ctx.frontier.yielding_domains(limit=30):
            yield "http", (lambda d=domain: run_deepen_domain(ctx, session, d))


def run_deepen_domain(
    ctx: SliceContext, session: HttpSession, domain: str
) -> SliceResult:
    ctx.frontier.reopen_domain(domain)
    return run_one_domain(ctx, session, domain, deepen=True)


def _quarantined(ctx: SliceContext, domain: str, limit: int = 3) -> bool:
    path = ctx.out_dir / "failures.jsonl"
    if not path.exists():
        return False
    count = 0
    tail = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-2000:]
    for line in tail:
        entry: dict[str, object] = {}
        with suppress(Exception):
            loaded: object = json.loads(line)
            if isinstance(loaded, dict):
                entry = cast(dict[str, object], loaded)
        ts = entry.get("ts")
        fresh = isinstance(ts, (int, float)) and (time.time() - float(ts)) < 3600
        if fresh and entry.get("lane") == "http" and entry.get("domain") == domain:
            count += 1
    return count >= limit
