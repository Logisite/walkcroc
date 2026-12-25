"""Browser walk slice: queue drain mini-walks plus whole-site deep walks."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any, TextIO, cast

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.fetch.proxyguard import has_healthy_proxy
from walkcroc.slices.browser_walk.deep import deep_walk
from walkcroc.slices.browser_walk.pool import browser_pool, open_browser, pool_deep
from walkcroc.slices.browser_walk.queue import merge_queue, prune_queue, select_targets
from walkcroc.slices.browser_walk.render import BrowserLike
from walkcroc.slices.browser_walk.scrape import scrape_page

__all__ = [
    "BrowserLike",
    "browser_pool",
    "browser_ready",
    "collect",
    "deep_walk",
    "drain_batch",
    "fetch_browser_module",
    "merge_queue",
    "open_browser",
    "pool_deep",
    "prune_queue",
    "quanta",
    "scrape_page",
    "select_targets",
]


def _proxy_blocked(ctx: SliceContext) -> bool:
    endpoints = list(getattr(ctx.config, "proxy_endpoints", []) or [])
    return bool(endpoints) and not has_healthy_proxy(endpoints)


def _seq_proxy_url(ctx: SliceContext) -> str | None:
    endpoints = list(getattr(ctx.config, "proxy_endpoints", []) or [])
    for entry in endpoints:
        url = entry.get("url")
        if url:
            return str(url)
    return None


def _all_retryable(recs: list[dict[str, Any]]) -> bool:
    if not recs:
        return False
    for rec in recs:
        err = str(rec.get("error") or "")
        if err.startswith("proxy_unavailable") or "Timeout" in err:
            continue
        return False
    return True


def _proxy_failed_urls(
    targets: list[dict[str, Any]], per_target: list[list[dict[str, Any]]]
) -> set[str]:
    failed: set[str] = set()
    for target, recs in zip(targets, per_target, strict=False):
        if _all_retryable(recs):
            failed.add(str(target.get("url", "")))
    return failed


def _capture_dir(ctx: SliceContext) -> Path | None:
    if getattr(ctx.config, "capture_on_failure", False):
        return ctx.out_dir / "captures"
    return None


def _seq_profile(ctx: SliceContext) -> dict[str, Any] | None:
    profiles = list(getattr(ctx.config, "browser_profiles", []) or [])
    return profiles[0] if profiles else None


def _capture_str(ctx: SliceContext) -> str:
    found = _capture_dir(ctx)
    return str(found) if found is not None else ""


def browser_ready() -> bool:
    """True when a launcher is installed and its paired browser binary is."""
    from walkcroc.slices.browser_walk import engine

    return engine.package_available() and engine.browser_present()


def fetch_browser_module() -> str | None:
    """Module whose CLI installs the paired browser, or None."""
    from walkcroc.slices.browser_walk import engine

    return engine.fetch_module()


def _available() -> bool:
    return browser_ready()


def _error_rec(domain: str, url: str, e: Exception) -> dict[str, Any]:
    return {
        "domain": domain,
        "url": url,
        "attempts": 2,
        "errors": [str(e)[:200]],
        "error": str(e)[:200],
        "emails": [],
    }


def _settle(ctx: SliceContext) -> tuple[float, int]:
    cfg = ctx.config
    settle = float(getattr(cfg, "browser_settle_ms", 4000) or 4000)
    steps = int(getattr(cfg, "browser_scroll_steps", 6) or 6)
    return settle, steps


def _workers(ctx: SliceContext) -> int:
    return max(1, int(getattr(ctx.config, "browser_workers", 1) or 1))


def _account_recs(
    ctx: SliceContext,
    result: SliceResult,
    recs: list[dict[str, Any]],
    lane: str,
    fh: TextIO,
) -> None:
    for rec in recs:
        _record_respawn(ctx, rec)
        if rec.get("error"):
            result.errors += 1
            errs = rec.get("errors") or [rec["error"]]
            for i, err in enumerate(errs, 1):
                ctx.log_failure(
                    lane,
                    str(rec.get("url", "")),
                    str(err),
                    domain=str(rec.get("domain", "")),
                    attempt=i,
                )
        else:
            result.pages += 1
            src = str(rec.get("final_url") or rec.get("url", ""))
            emails = cast(list[Any], rec.get("emails") or [])
            for em in emails:
                if ctx.deposit_email(str(em), src):
                    result.emails += 1
                else:
                    result.skipped += 1
        rec.pop("final_url", None)
        fh.write(json.dumps(rec) + "\n")
        fh.flush()


def _drain_pool(
    ctx: SliceContext, targets: list[dict[str, Any]], workers: int
) -> tuple[list[list[dict[str, Any]]], set[str]] | None:
    settle, steps = _settle(ctx)
    tasks = [
        (str(t.get("domain", "")), 6, 90, str(t.get("url", "")), "", settle, steps)
        for t in targets
    ]
    pooled = _pool_map_or_none(ctx, tasks, workers, "browser")
    if pooled is None:
        return None
    return pooled, {str(t.get("url", "")) for t in targets}


def _drain_sequential(
    ctx: SliceContext, targets: list[dict[str, Any]]
) -> tuple[list[list[dict[str, Any]]], set[str]]:
    per_target: list[list[dict[str, Any]]] = []
    processed: set[str] = set()
    cm = open_browser(_seq_proxy_url(ctx), _seq_profile(ctx))
    browser = cm.__enter__()
    try:
        for t in targets:
            if ctx.stop.is_set():
                break
            url = str(t.get("url", ""))
            try:
                recs = deep_walk(
                    browser,
                    str(t.get("domain", "")),
                    6,
                    90,
                    ctx.stop.is_set,
                    url or None,
                    capture_dir=_capture_dir(ctx),
                    settle_ms=_settle(ctx)[0],
                    scroll_steps=_settle(ctx)[1],
                )
            except Exception as e:
                recs = [_error_rec(str(t.get("domain", "")), url, e)]
            if not _all_retryable(recs):
                processed.add(url)
            per_target.append(recs)
    finally:
        cm.__exit__(None, None, None)
    return per_target, processed


def _pool_map_or_none(
    ctx: SliceContext,
    tasks: Sequence[tuple[Any, ...]],
    workers: int,
    lane: str,
) -> list[list[dict[str, Any]]] | None:
    if ctx.browser_fleet is not None:
        try:
            return ctx.browser_fleet.map_tasks(tasks, ctx.stop)
        except Exception as e:
            ctx.log_failure(lane, "", f"fleet failed: {type(e).__name__}: {e}")
            return None
    try:
        with browser_pool(min(workers, len(tasks)), _seq_proxy_url(ctx)) as pool:
            async_res = pool.map_async(pool_deep, tasks)
            while not async_res.ready():
                if ctx.stop.is_set():
                    pool.terminate()
                    pool.join()
                    return None
                time.sleep(0.1)
            return async_res.get()
    except Exception as e:
        ctx.log_failure(lane, "", f"pool failed: {type(e).__name__}: {e}")
        return None


def _record_respawn(ctx: SliceContext, rec: dict[str, Any]) -> None:
    if not rec.get("respawned"):
        return
    entry = {
        "ts": time.time(),
        "event": "browser.respawned",
        "domain": str(rec.get("domain", "")),
        "url": str(rec.get("url", "")),
    }
    with (ctx.out_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
        fh.flush()


def _run_drain_targets(
    ctx: SliceContext, targets: list[dict[str, Any]]
) -> tuple[list[list[dict[str, Any]]], set[str]]:
    workers = _workers(ctx)
    if workers > 1 and len(targets) > 3 and not ctx.stop.is_set():
        pooled = _drain_pool(ctx, targets, workers)
        if pooled is not None:
            return pooled
        if ctx.browser_fleet is not None:
            ctx.log_failure("browser", "", "fleet batch abandoned; rows stay queued")
            return [], set()
    return _drain_sequential(ctx, targets)


def _drain(
    ctx: SliceContext,
    result: SliceResult,
    limit: int = 150,
    domains: set[str] | None = None,
) -> None:
    lines = ctx.frontier.read_browser_queue()
    if not lines:
        return
    targets, _remaining, skipped_assets, skipped_dead = select_targets(lines, limit)
    if domains is not None:
        targets = [t for t in targets if str(t.get("domain", "")) in domains]
    result.skipped += skipped_assets + skipped_dead
    if not targets:
        ctx.frontier.rewrite_browser_queue(prune_queue(lines))
        return
    if _proxy_blocked(ctx):
        result.skipped += len(targets)
        return
    per_target, processed = _run_drain_targets(ctx, targets)
    processed = processed - _proxy_failed_urls(targets, per_target)
    with (ctx.out_dir / "browser_results.jsonl").open("a") as fh:
        for recs in per_target:
            _account_recs(ctx, result, recs, "browser", fh)
    ctx.frontier.rewrite_browser_queue(
        prune_queue(merge_queue(ctx.frontier.read_browser_queue(), processed))
    )


def _run_deep_domains(
    ctx: SliceContext, domains: list[str], max_pages: int, budget: int
) -> list[list[dict[str, Any]]]:
    workers = _workers(ctx)
    if workers > 1 and len(domains) > 1 and not ctx.stop.is_set():
        cap = _capture_str(ctx)
        settle, steps = _settle(ctx)
        tasks = [(d, max_pages, budget, None, cap, settle, steps) for d in domains]
        pooled = _pool_map_or_none(ctx, tasks, workers, "deep")
        if pooled is not None:
            return pooled
    per_domain: list[list[dict[str, Any]]] = []
    cm = open_browser(_seq_proxy_url(ctx), _seq_profile(ctx))
    browser = cm.__enter__()
    try:
        for domain in domains:
            if ctx.stop.is_set():
                break
            try:
                per_domain.append(
                    deep_walk(
                        browser,
                        domain,
                        max_pages,
                        budget,
                        ctx.stop.is_set,
                        None,
                        capture_dir=_capture_dir(ctx),
                        settle_ms=_settle(ctx)[0],
                        scroll_steps=_settle(ctx)[1],
                    )
                )
            except Exception as e:
                rec = _error_rec(domain, f"https://{domain}/", e)
                ctx.log_failure(
                    "deep", str(rec["url"]), str(rec["error"]), domain=domain
                )
                per_domain.append([rec])
    finally:
        cm.__exit__(None, None, None)
    return per_domain


def _deep(
    ctx: SliceContext, result: SliceResult, domains: list[str] | None = None
) -> None:
    domains = list(ctx.deep_domains) if domains is None else list(domains)
    if _proxy_blocked(ctx):
        return
    if not domains:
        return
    max_pages = int(getattr(ctx.config, "deep_max_pages", 15) or 15)
    budget = int(getattr(ctx.config, "domain_time_budget", 180) or 180) * 2
    per_domain = _run_deep_domains(ctx, domains, max_pages, budget)
    with (ctx.out_dir / "deep_results.jsonl").open("a") as fh:
        for recs in per_domain:
            _account_recs(ctx, result, recs, "deep", fh)


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    if not _available():
        return result
    _drain(ctx, result)
    _deep(ctx, result)
    return result


def drain_batch(
    ctx: SliceContext, limit: int, domains: list[str] | None = None
) -> SliceResult:
    result = SliceResult()
    _drain(ctx, result, limit, set(domains) if domains else None)
    return result


def _batch_deep(ctx: SliceContext, domains: list[str]) -> SliceResult:
    result = SliceResult()
    _deep(ctx, result, domains)
    return result


def quanta(
    ctx: SliceContext, domains: list[str] | None = None
) -> Iterator[tuple[str, Callable[[], SliceResult]]]:
    if not _available():
        return
    limit = int(getattr(ctx.config, "browser_batch_pages", 20) or 20)
    max_batches = int(getattr(ctx.config, "browser_max_batches", 25) or 25)
    batches = 0
    while (
        ctx.frontier.read_browser_queue()
        and not ctx.stop.is_set()
        and batches < max_batches
    ):
        batches += 1
        yield "browser", (lambda: drain_batch(ctx, limit, domains))
    deep_all = list(ctx.deep_domains)
    if domains is not None:
        wanted = set(domains)
        deep_all = [d for d in deep_all if d in wanted]
    for start in range(0, len(deep_all), 2):
        chunk = deep_all[start : start + 2]
        yield "browser", (lambda c=chunk: _batch_deep(ctx, c))
