"""Browser drainer: feeds the fleet from the queue and stops on the event."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from walkcroc.daemon.browser_drain import BrowserDrainer
from walkcroc.daemon.browser_fleet import BrowserFleet
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB


def _worker(task: tuple[str, ...]) -> list[dict[str, object]]:
    return [
        {
            "domain": task[0],
            "url": task[3] if len(task) > 3 else "",
            "emails": ["founder@fixture.dev"],
        }
    ]


def _wait_queue_empty(frontier: Frontier, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not frontier.read_browser_queue():
            return True
        time.sleep(0.05)
    return False


def test_drainer_empties_queue_and_stops(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    cfg = CrawlConfig(out_dir=out, browser_lane=True, browser_workers=2)
    stop = threading.Event()
    fleet = BrowserFleet(2, worker_fn=_worker)
    fleet.start()
    frontier = Frontier(out / "frontier.db")
    graph = GraphDB(out / "graph.db")
    drainer = BrowserDrainer(
        out, cfg, frontier, graph, fleet, stop, interval=0.05, limit=4
    )
    try:
        for idx in range(4):
            frontier.append_browser_queue(
                {
                    "domain": "fixture.dev",
                    "url": f"https://fixture.dev/{idx}",
                    "reason": "js_empty_or_thin",
                }
            )
        drainer.start()
        assert _wait_queue_empty(frontier)
        stats = drainer.stats()
        assert stats["batches"] >= 1
        assert stats["pages"] >= 1
        assert stats["queue"] == 0
        assert (out / "browser_results.jsonl").exists()
    finally:
        stop.set()
        drainer.join(timeout=10)
        fleet.shutdown()
        frontier.close()
        graph.close()
