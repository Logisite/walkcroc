"""One crawl cycle over registry slices or desired-state specs."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from walkcroc.bootstrap.context import build_context
from walkcroc.bootstrap.progress import checkpoint, maybe_reorganise
from walkcroc.bootstrap.runner import run_slice_quanta
from walkcroc.bootstrap.specs import run_specs
from walkcroc.daemon.specs import Spec
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import BrowserFleetPort
from walkcroc.slices.registry import SLICES, enabled_slices


def run_cycle(
    out_dir: Path,
    seeds: set[str] | list[str],
    config: CrawlConfig | None = None,
    names: list[str] | None = None,
    deep_domains: list[str] | None = None,
    stop: threading.Event | None = None,
    browser_fleet: BrowserFleetPort | None = None,
    specs: list[Spec] | None = None,
) -> dict[str, Any]:
    ctx = build_context(
        out_dir,
        seeds,
        config,
        deep_domains,
        stop=stop,
        browser_fleet=browser_fleet,
    )
    stats: dict[str, Any] = {"emails": 0, "pages": 0, "domains": len(ctx.seeds)}
    try:
        if specs is not None:
            run_specs(ctx, stats, specs)
            stats["graph"] = ctx.graph.stats()
            stats["frontier"] = ctx.frontier.stats()
            return stats
        wanted = names if names is not None else enabled_slices(ctx.config)
        for name in wanted:
            if ctx.stop.is_set():
                break
            entry = SLICES.get(name)
            if entry is None:
                continue
            run_slice_quanta(ctx, stats, name, entry)
        maybe_reorganise(ctx, set(ctx.seeds))
        checkpoint(ctx)
        stats["graph"] = ctx.graph.stats()
        stats["frontier"] = ctx.frontier.stats()
        return stats
    finally:
        ctx.close()
