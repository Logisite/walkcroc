"""Deepen pass: reopen yielding domains with larger budgets."""

from __future__ import annotations

import re
from typing import TextIO

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.fetch.fetcher import Fetcher
from walkcroc.kernel.fetch.robots import RobotsCache
from walkcroc.slices.http_walk.walk import crawl_domain


def run_deepen(
    ctx: SliceContext,
    result: SliceResult,
    fetcher: Fetcher,
    robots: RobotsCache,
    priority_re: re.Pattern[str],
    fh: TextIO,
    cc_cache: dict[str, list[str]],
) -> None:
    cfg = ctx.config
    yielding = ctx.frontier.yielding_domains(limit=30)
    for domain in yielding:
        if ctx.stop.is_set():
            break
        ctx.frontier.reopen_domain(domain)
        summary = crawl_domain(
            ctx,
            fetcher,
            robots,
            domain,
            max_pages=cfg.deepen_max_pages,
            max_depth=cfg.deepen_max_depth,
            budget_seconds=cfg.domain_time_budget,
            priority_re=priority_re,
            fh=fh,
            cc_cache=cc_cache,
            with_commoncrawl=cfg.with_commoncrawl,
        )
        result.pages += summary.pages
        result.emails += summary.deposited
        result.errors += summary.failed
        result.skipped += summary.browser_queued + summary.blocked_robots
