"""HTTP walk slice: pass-1 crawl plus the deepen pass over yielding domains."""

from __future__ import annotations

import re

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.fetch.fetcher import Fetcher
from walkcroc.kernel.fetch.robots import RobotsCache
from walkcroc.slices.http_walk.deepen import run_deepen
from walkcroc.slices.http_walk.walk import crawl_domain


def collect(ctx: SliceContext) -> SliceResult:
    cfg = ctx.config
    result = SliceResult()
    ctx.metrics["link_seeds_this_cycle"] = 0
    ctx.frontier.register_domains(list(ctx.seeds))
    domains = ctx.frontier.pending_domains(limit=cfg.max_domains_per_cycle)
    if not domains:
        return result
    fetcher = Fetcher(cfg)
    robots = RobotsCache(cfg.user_agent)
    priority_re = re.compile(cfg.follow_priority_re)
    cc_cache: dict[str, list[str]] = {}
    with (ctx.out_dir / "http_results.jsonl").open("a", encoding="utf-8") as fh:
        for domain in domains:
            if ctx.stop.is_set():
                break
            summary = crawl_domain(
                ctx,
                fetcher,
                robots,
                domain,
                max_pages=cfg.max_pages_per_domain,
                max_depth=cfg.max_depth,
                budget_seconds=cfg.domain_time_budget,
                priority_re=priority_re,
                fh=fh,
                cc_cache=cc_cache,
                with_commoncrawl=cfg.with_commoncrawl,
            )
            if summary.skipped_done:
                result.skipped += 1
                continue
            result.pages += summary.pages
            result.emails += summary.deposited
            result.errors += summary.failed
            result.skipped += summary.browser_queued + summary.blocked_robots
            if summary.pages == 0 and summary.failed:
                ctx.log_failure("http", domain, "no pages fetched", domain=domain)
        if cfg.deepen_pass and not ctx.stop.is_set():
            run_deepen(ctx, result, fetcher, robots, priority_re, fh, cc_cache)
    return result
