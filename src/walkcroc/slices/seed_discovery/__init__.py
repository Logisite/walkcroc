"""Seed discovery slice: register candidate domains from external pools.

One behaviour, one registry line, submodules per source. Every source
funnels through register.register_candidates so registrable-domain
policy, denylist, frontier dedupe, provenance and events are identical.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.seed_discovery import (
    commoncrawl,
    ct_feed,
    formd,
    github_repos,
    job_boards,
    product_hunt,
)

SOURCES: dict[str, Callable[[SliceContext], SliceResult]] = {
    "github_repos": github_repos.collect,
    "ct_feed": ct_feed.collect,
    "product_hunt": product_hunt.collect,
    "job_boards": job_boards.collect,
    "formd": formd.collect,
    "commoncrawl": commoncrawl.collect,
}


def quanta(
    ctx: SliceContext,
) -> Iterator[tuple[str, Callable[[], SliceResult]]]:
    enabled = list(getattr(ctx.config, "seed_discovery_sources", []) or [])
    for name in enabled:
        fn = SOURCES.get(name)
        if fn is not None:
            yield "seeds:" + name, (lambda f=fn: f(ctx))


def collect(ctx: SliceContext) -> SliceResult:
    total = SliceResult()
    for _name, fn in quanta(ctx):
        if ctx.stop.is_set():
            break
        r = fn()
        total.pages += r.pages
        total.emails += r.emails
        total.errors += r.errors
        total.skipped += r.skipped
    return total
