"""Per-domain HTTP walk: priority heap over the durable branch queue."""

from __future__ import annotations

import heapq
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TextIO
from urllib.parse import urlparse

from walkcroc.kernel.context import SliceContext
from walkcroc.kernel.fetch.extract import PageExtraction, extract_document, is_pdf
from walkcroc.kernel.fetch.fetcher import Fetcher, FetchResult
from walkcroc.kernel.fetch.robots import RobotsCache
from walkcroc.slices.http_walk.seeds import base_candidates, seed_from_links, seed_urls

PushFn = Callable[[int, str, int], None]
HeapItem = tuple[int, int, str, int]


@dataclass
class DomainSummary:
    domain: str
    pages: int = 0
    deposited: int = 0
    found: set[str] = field(default_factory=set)
    browser_queued: int = 0
    link_seeds: int = 0
    blocked_robots: int = 0
    failed: int = 0
    skipped_done: bool = False


def _host_key(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def _pacing_delay(
    ctx: SliceContext,
    fetcher: Fetcher,
    robots: RobotsCache,
    origin: str,
    url: str,
) -> float:
    cfg = ctx.config
    delay = cfg.delay_seconds
    if cfg.respect_robots:
        rd = robots.crawl_delay(origin, url, fetcher.fetch_text)
        if rd:
            delay = max(delay, min(float(rd), 30.0))
    return delay


def _deposit(
    ctx: SliceContext, summary: DomainSummary, extraction: PageExtraction, src: str
) -> None:
    for found_email in extraction.emails:
        summary.found.add(found_email.email)
        if ctx.deposit_email(found_email.email, src):
            summary.deposited += 1


def _queue_js_empty(
    ctx: SliceContext, summary: DomainSummary, extraction: PageExtraction, url: str
) -> None:
    thin = len(extraction.text.strip()) < 300
    few_links = len(extraction.links) < 3
    if thin and few_links and not extraction.emails:
        ctx.frontier.append_browser_queue(
            {"domain": summary.domain, "url": url, "reason": "js_empty_or_thin"}
        )
        summary.browser_queued += 1


def _enqueue_links(
    ctx: SliceContext,
    host: str,
    extraction: PageExtraction,
    depth: int,
    max_depth: int,
    priority_re: re.Pattern[str],
    push: PushFn,
) -> int:
    if depth >= max_depth:
        return 0
    added = 0
    for href in extraction.links:
        h = _host_key(href)
        if not (h == host or h.endswith("." + host)):
            continue
        hp = urlparse(href).path or "/"
        if any(hp.startswith(p) for p in ctx.config.skip_path_prefixes):
            continue
        if ctx.frontier.seen(href):
            continue
        pri = 70 if priority_re.search(hp) else 20
        push(pri, href, depth + 1)
        added += 1
    return added


def _handle_page(
    ctx: SliceContext,
    summary: DomainSummary,
    res: FetchResult,
    host: str,
    final_url: str,
    depth: int,
    max_depth: int,
    priority_re: re.Pattern[str],
    push: PushFn,
) -> tuple[int, list[dict[str, Any]], str]:
    extraction = extract_document(
        res.content_type,
        res.body or res.text.encode("utf-8", "ignore"),
        host,
        base_url=final_url,
        max_pdf_pages=int(getattr(ctx.config, "pdf_max_pages", 50)),
    )
    _deposit(ctx, summary, extraction, final_url)
    if not is_pdf(res.content_type, res.body):
        _queue_js_empty(ctx, summary, extraction, final_url)
    summary.link_seeds += seed_from_links(
        ctx, extraction.links, host, summary.domain, final_url, priority_re
    )
    added = _enqueue_links(ctx, host, extraction, depth, max_depth, priority_re, push)
    found_dicts = [e.to_dict() for e in extraction.emails]
    return added, found_dicts, extraction.title


def _visit(
    ctx: SliceContext,
    fetcher: Fetcher,
    robots: RobotsCache,
    origin: str,
    host: str,
    summary: DomainSummary,
    url: str,
    depth: int,
    max_depth: int,
    priority_re: re.Pattern[str],
    push: PushFn,
    fh: TextIO,
) -> None:
    cfg = ctx.config
    if cfg.respect_robots and not robots.can_fetch(origin, url, fetcher.fetch_text):
        summary.blocked_robots += 1
        return
    if summary.pages:
        ctx.stop.wait(_pacing_delay(ctx, fetcher, robots, origin, url))
    res = fetcher.fetch(url)
    final_url = res.final_url or url
    ctx.frontier.record_page(final_url, summary.domain, res.status)
    summary.pages += 1
    rec: dict[str, Any] = {
        "ts": time.time(),
        "domain": summary.domain,
        "url": url,
        "final_url": final_url,
        "status": res.status,
        "depth": depth,
        "truncated": res.truncated,
        "attempts": res.attempts,
        "error": res.error or None,
        "title": "",
        "emails": [],
        "links_enqueued": 0,
    }
    if res.ok and (res.body or res.text):
        added, found_dicts, title = _handle_page(
            ctx, summary, res, host, final_url, depth, max_depth, priority_re, push
        )
        rec["links_enqueued"] = added
        rec["link_seeds"] = summary.link_seeds
        rec["emails"] = found_dicts
        rec["title"] = title
    elif not res.ok:
        summary.failed += 1
        ctx.frontier.append_browser_queue(
            {
                "domain": summary.domain,
                "url": url,
                "reason": f"fetch_failed:{res.error or res.status}",
            }
        )
        summary.browser_queued += 1
    fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    fh.flush()


def _pop_valid(
    ctx: SliceContext, domain: str, heap: list[HeapItem]
) -> tuple[str, int] | None:
    prefixes = ctx.config.skip_path_prefixes
    while heap:
        _negpri, _seq, url, depth = heapq.heappop(heap)
        ctx.frontier.dequeue_url(domain, url)
        if ctx.frontier.seen(url):
            continue
        path = urlparse(url).path or "/"
        if any(path.startswith(p) for p in prefixes):
            continue
        return url, depth
    return None


def _seed_heap(
    ctx: SliceContext,
    fetcher: Fetcher,
    domain: str,
    origin: str,
    priority_re: re.Pattern[str],
    cc_cache: dict[str, list[str]],
    with_commoncrawl: bool,
    heap: list[HeapItem],
    queued: set[str],
    push: PushFn,
) -> None:
    for pri, url, depth in ctx.frontier.queued_urls(domain):
        if url not in queued:
            queued.add(url)
            heapq.heappush(heap, (-pri, len(queued), url, depth))
    for pri, url, depth in seed_urls(
        domain, origin, fetcher.fetch_text, priority_re, cc_cache, with_commoncrawl
    ):
        push(pri, url, depth)


def crawl_domain(
    ctx: SliceContext,
    fetcher: Fetcher,
    robots: RobotsCache,
    domain: str,
    *,
    max_pages: int,
    max_depth: int,
    budget_seconds: int,
    priority_re: re.Pattern[str],
    fh: TextIO,
    cc_cache: dict[str, list[str]],
    with_commoncrawl: bool,
) -> DomainSummary:
    summary = DomainSummary(domain=domain)
    frontier = ctx.frontier
    frontier.register_domains([domain])
    if frontier.is_done(domain):
        summary.skipped_done = True
        return summary
    started = time.time()
    origin = base_candidates(domain)[0]
    host = _host_key(origin + "/") or domain.split(":")[0]
    heap: list[HeapItem] = []
    queued: set[str] = set()
    seq = 0

    def push(priority: int, url: str, depth: int) -> None:
        nonlocal seq
        if url in queued:
            return
        queued.add(url)
        seq += 1
        heapq.heappush(heap, (-priority, seq, url, depth))
        frontier.enqueue_url(domain, url, priority, depth)

    _seed_heap(
        ctx,
        fetcher,
        domain,
        origin,
        priority_re,
        cc_cache,
        with_commoncrawl,
        heap,
        queued,
        push,
    )
    while heap and not ctx.stop.is_set():
        if summary.pages >= max_pages:
            break
        if (time.time() - started) > budget_seconds:
            break
        popped = _pop_valid(ctx, domain, heap)
        if popped is None:
            break
        url, depth = popped
        _visit(
            ctx,
            fetcher,
            robots,
            origin,
            host,
            summary,
            url,
            depth,
            max_depth,
            priority_re,
            push,
            fh,
        )
    remaining = frontier.queue_len(domain)
    if remaining > 0 and summary.pages > 0:
        frontier.finish_domain_status(
            domain, summary.pages, len(summary.found), "partial"
        )
    else:
        frontier.finish_domain(
            domain, summary.pages, len(summary.found), summary.pages > 0
        )
    return summary
