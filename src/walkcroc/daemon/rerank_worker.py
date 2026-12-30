"""Dedicated re-rank worker thread owned by the daemon.

One worker for this one requirement: loop over already-found domains
in bounded pages, run the rerank slice, publish stats for the panels.
Writes are overwrite-only bounded props (see slices/rerank_intel), so
the single graph DB does not grow per pass. Supervisor-registered via
an on-shutdown join hook; dies with the daemon.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from walkcroc.daemon import lifecycle
from walkcroc.kernel.context import SliceContext
from walkcroc.slices.rerank_intel import collect

if TYPE_CHECKING:
    from collections.abc import Callable

    from walkcroc.kernel.config import CrawlConfig
    from walkcroc.kernel.frontier import Frontier
    from walkcroc.kernel.graph import GraphDB


class RerankWorker:
    """Re-ranks already-found graph domains until the daemon stops."""

    def __init__(
        self,
        out_dir: Path,
        config: CrawlConfig,
        frontier: Frontier,
        graph: GraphDB,
        stop: threading.Event,
        event_log: Path | None = None,
        on_stats: Callable[[dict[str, Any]], None] | None = None,
        interval: float = 30.0,
        batch: int = 200,
    ) -> None:
        self.out_dir = Path(out_dir)
        self.config = config
        self.frontier = frontier
        self.graph = graph
        self.stop = stop
        self.event_log = event_log
        self.on_stats = on_stats
        self.interval = interval
        self.batch = batch
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._offset = 0
        self._stats: dict[str, Any] = {
            "passes": 0,
            "domains": 0,
            "last_duration_s": 0.0,
            "running": False,
        }

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._stats)

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._loop, name="rerank-worker", daemon=True
        )
        self._thread.start()

    def join(self, timeout: float = 10.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _event(self, name: str, fields: dict[str, Any]) -> None:
        if self.event_log is not None:
            lifecycle.append_event(self.event_log, name, fields)

    def _publish(
        self,
        running: bool | None = None,
        passes: int | None = None,
        domains: int | None = None,
        last_duration_s: float | None = None,
    ) -> None:
        with self._lock:
            if running is not None:
                self._stats["running"] = running
            if passes is not None:
                self._stats["passes"] = passes
            if domains is not None:
                self._stats["domains"] = domains
            if last_duration_s is not None:
                self._stats["last_duration_s"] = last_duration_s
            published = dict(self._stats)
        if self.on_stats is not None:
            self.on_stats(published)

    def _loop(self) -> None:
        self._publish(running=True)
        try:
            while not self.stop.is_set():
                labels = self.graph.domain_labels(self.batch, self._offset)
                if not labels:
                    self._offset = 0
                    self.stop.wait(self.interval)
                    continue
                self._offset += len(labels)
                started = time.monotonic()
                ctx = SliceContext(
                    graph=self.graph,
                    frontier=self.frontier,
                    seeds=set(labels),
                    config=self.config,
                    out_dir=self.out_dir,
                    stop=self.stop,
                )
                result = collect(ctx)
                self._publish(
                    passes=self.stats()["passes"] + 1,
                    domains=self.stats()["domains"] + result.pages,
                    last_duration_s=round(time.monotonic() - started, 3),
                )
                self.stop.wait(self.interval)
        except Exception as e:
            self._event(
                "rerank.worker_failed", {"error": f"{type(e).__name__}: {e}"[:300]}
            )
        finally:
            self._publish(running=False)
            self._event("rerank.worker_stopped", self.stats())
