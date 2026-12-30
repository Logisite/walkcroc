"""Slice registry: the one wiring table of scrape behaviours."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import NamedTuple

from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.ats_intel import collect as _ats_collect
from walkcroc.slices.ats_intel import quanta as _ats_quanta
from walkcroc.slices.browser_walk import collect as _browser_collect
from walkcroc.slices.browser_walk import quanta as _browser_quanta
from walkcroc.slices.clone_mine import collect as _clone_collect
from walkcroc.slices.clone_mine import quanta as _clone_quanta
from walkcroc.slices.dns_intel import collect as _dns_collect
from walkcroc.slices.dns_intel import quanta as _dns_quanta
from walkcroc.slices.graphwalk import collect as _graphwalk_collect
from walkcroc.slices.hn_intel import collect as _hn_collect
from walkcroc.slices.http_walk import collect as _http_collect
from walkcroc.slices.http_walk.quanta import quanta as _http_quanta
from walkcroc.slices.registries import collect as _registries_collect
from walkcroc.slices.registries import quanta as _registries_quanta
from walkcroc.slices.rerank_intel import collect as _rerank_collect
from walkcroc.slices.rerank_intel import quanta as _rerank_quanta
from walkcroc.slices.seed_discovery import collect as _seeds_collect
from walkcroc.slices.seed_discovery import quanta as _seeds_quanta
from walkcroc.slices.stage_intel import collect as _stage_collect
from walkcroc.slices.stage_intel import quanta as _stage_quanta


class SliceEntry(NamedTuple):
    collect: Callable[[SliceContext], SliceResult]
    flag: str | None
    quanta: (
        Callable[[SliceContext], Iterator[tuple[str, Callable[[], SliceResult]]]] | None
    ) = None


SLICES: dict[str, SliceEntry] = {
    "dns": SliceEntry(_dns_collect, "intel_dns", _dns_quanta),
    "registries": SliceEntry(
        _registries_collect, "intel_registries", _registries_quanta
    ),
    "hn": SliceEntry(_hn_collect, "intel_hn"),
    "graphwalk": SliceEntry(_graphwalk_collect, "graph_expand_depth"),
    "seeds": SliceEntry(_seeds_collect, "intel_seeds", _seeds_quanta),
    "stage": SliceEntry(_stage_collect, "intel_stage", _stage_quanta),
    "ats": SliceEntry(_ats_collect, "intel_ats", _ats_quanta),
    "rerank": SliceEntry(_rerank_collect, "intel_rerank", _rerank_quanta),
    "http": SliceEntry(_http_collect, "http_lane", _http_quanta),
    "browser": SliceEntry(_browser_collect, "browser_lane", _browser_quanta),
    "clone": SliceEntry(_clone_collect, "clone_lane", _clone_quanta),
}


def enabled_slices(config: CrawlConfig) -> list[str]:
    enabled: list[str] = []
    for name, entry in SLICES.items():
        value = True if entry.flag is None else getattr(config, entry.flag, True)
        if value:
            enabled.append(name)
    return enabled


def run_slices(
    ctx: SliceContext, names: list[str] | None = None
) -> dict[str, SliceResult]:
    wanted = names if names is not None else enabled_slices(ctx.config)
    results: dict[str, SliceResult] = {}
    for name in wanted:
        entry = SLICES.get(name)
        if entry is None:
            continue
        try:
            results[name] = entry.collect(ctx)
        except Exception as e:
            ctx.log_failure(name, "", f"{type(e).__name__}: {e}", attempt=1)
            results[name] = SliceResult(errors=1)
    return results
