"""Continuous browser queue drainer owned by the daemon.

The fleet only works while a batch is dispatched, so a cycle that spends
minutes in HTTP leaves the workers idle next to a non-empty queue. This
thread owns the browser queue for the daemon's lifetime: dispatch a
batch, record results, prune dead rows, repeat, and wait on the stop
event when there is nothing left.

It is a daemon adapter over injected ports: the frontier and graph
handles belong to the daemon host, the fleet arrives as a
``BrowserFleetPort``, and drain work goes through the browser slice's
public entry point. Exactly one owner: the composition root sets
``config.browser_drainer`` so the crawl cycle stops emitting browser
pieces while this runs, and the fleet serialises ``map_tasks`` so a
deep-walk piece can never interleave batches with the drainer.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from walkcroc.daemon import lifecycle
from walkcroc.kernel.context import BrowserFleetPort, SliceContext, SliceResult
from walkcroc.slices.browser_walk import drain_batch

if TYPE_CHECKING:
    from collections.abc import Callable

    from walkcroc.kernel.config import CrawlConfig
    from walkcroc.kernel.frontier import Frontier
    from walkcroc.kernel.graph import GraphDB


class BrowserDrainer:
    """Feeds the browser fleet from the queue until the daemon stops."""

    def __init__(
        self,
        out_dir: Path,
        config: CrawlConfig,
        frontier: Frontier,
        graph: GraphDB,
        fleet: BrowserFleetPort,
        stop: threading.Event,
        event_log: Path | None = None,
        on_stats: Callable[[dict[str, Any]], None] | None = None,
        interval: float = 0.5,
        limit: int = 20,
    ) -> None:
        self.out_dir = Path(out_dir)
        self.config = config
        self.frontier = frontier
        self.graph = graph
        self.fleet = fleet
        self.stop = stop
        self.event_log = event_log
        self.on_stats = on_stats
        self.interval = interval
        self.limit = limit
        self._thread: threading.Thread | None = None
        self._stats_lock = threading.Lock()
        self._stats: dict[str, Any] = {
            "batches": 0,
            "pages": 0,
            "emails": 0,
            "errors": 0,
            "skipped": 0,
            "queue": 0,
            "last_duration_s": 0.0,
        }

    def stats(self) -> dict[str, Any]:
        with self._stats_lock:
            return dict(self._stats)

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._loop, name="browser-drain", daemon=True
        )
        self._thread.start()

    def join(self, timeout: float = 10.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def _context(self) -> SliceContext:
        return SliceContext(
            graph=self.graph,
            frontier=self.frontier,
            seeds=set(),
            config=self.config,
            out_dir=self.out_dir,
            stop=self.stop,
            browser_fleet=self.fleet,
        )

    def _event(self, name: str, fields: dict[str, Any]) -> None:
        if self.event_log is not None:
            lifecycle.append_event(self.event_log, name, fields)

    def _record(self, result: SliceResult, duration: float, queue: int) -> None:
        with self._stats_lock:
            self._stats["batches"] += 1
            self._stats["pages"] += result.pages
            self._stats["emails"] += result.emails
            self._stats["errors"] += result.errors
            self._stats["skipped"] += result.skipped
            self._stats["last_duration_s"] = round(duration, 3)
            self._stats["queue"] = queue
            published = dict(self._stats)
        if self.on_stats is not None:
            self.on_stats(published)

    def _loop(self) -> None:
        ctx = self._context()
        try:
            while not self.stop.is_set():
                queue = len(self.frontier.read_browser_queue())
                if queue == 0:
                    self.stop.wait(self.interval)
                    continue
                started = time.monotonic()
                result = drain_batch(ctx, self.limit)
                elapsed = time.monotonic() - started
                remaining = len(self.frontier.read_browser_queue())
                self._record(result, elapsed, remaining)
                if result.pages == 0 and result.errors == 0:
                    self.stop.wait(self.interval)
        except Exception as e:
            self._event(
                "browser.drain_failed", {"error": f"{type(e).__name__}: {e}"[:300]}
            )
        finally:
            self._event("browser.drain_stopped", self.stats())
