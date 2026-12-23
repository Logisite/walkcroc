"""Composition root for one crawl context."""

from __future__ import annotations

import threading
from pathlib import Path

from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import BrowserFleetPort, SliceContext
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB


def build_context(
    out_dir: Path,
    seeds: set[str] | list[str],
    config: CrawlConfig | None = None,
    deep_domains: list[str] | None = None,
    stop: threading.Event | None = None,
    browser_fleet: BrowserFleetPort | None = None,
) -> SliceContext:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = config or CrawlConfig(out_dir=out_dir)
    seed_set = {str(s).lower().removeprefix("www.") for s in seeds}
    frontier = Frontier(out_dir / "frontier.db")
    frontier.register_domains(sorted(seed_set))
    return SliceContext(
        graph=GraphDB(out_dir / "graph.db"),
        frontier=frontier,
        seeds=seed_set,
        config=cfg,
        out_dir=out_dir,
        deep_domains=list(deep_domains or []),
        stop=stop if stop is not None else threading.Event(),
        browser_fleet=browser_fleet,
    )
