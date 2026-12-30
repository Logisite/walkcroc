"""Daemon shared state and its path defaults."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from walkcroc.daemon.browser_fleet import BrowserFleet
    from walkcroc.daemon.specs import SpecRegistry
    from walkcroc.kernel.config import CrawlConfig
    from walkcroc.kernel.frontier import Frontier
    from walkcroc.kernel.graph import GraphDB


@dataclass
class DaemonState:
    """Live state shared by the API, the watcher and the serve loop."""

    out_dir: Path
    state_dir: Path
    host: str
    port: int
    token: str
    stop: threading.Event
    started_at: float
    frontier: Frontier | None = None
    graph: GraphDB | None = None
    fleet: BrowserFleet | None = None
    phase: str = "starting"
    config_version: int = 0
    restart_required: list[str] = field(default_factory=list)
    mode: str = "cycle"
    timezone: str = "UTC"
    browser_drain: dict[str, object] = field(default_factory=dict)
    rerank: dict[str, object] = field(default_factory=dict)
    specs_registry: SpecRegistry | None = None
    crawl_config: CrawlConfig | None = None

    def close_handles(self) -> None:
        if self.frontier is not None:
            self.frontier.close()
            self.frontier = None
        if self.graph is not None:
            self.graph.close()
            self.graph = None


def default_out_dir() -> Path:
    return Path.home() / ".local" / "share" / "walkcroc"


def default_state_dir() -> Path:
    return Path.home() / ".local" / "state" / "walkcroc"


def event_log_path(state_dir: Path) -> Path:
    return state_dir / "logs" / "walkcroc.jsonl"
