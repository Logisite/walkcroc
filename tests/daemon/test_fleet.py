"""Browser fleet: persistent workers, graceful resize, respawn."""

import json
import os
import signal
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from walkcroc.daemon.browser_fleet import BrowserFleet


def _fake_task(task: tuple[str, int, int, str | None]) -> list[dict[str, Any]]:
    time.sleep(0.2)
    return [{"domain": task[0], "url": task[3] or "", "emails": []}]


def _wait_for(predicate: Callable[[], bool], timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return predicate()


def test_fleet_maps_resizes_and_respawns(tmp_path: Path) -> None:
    log_path = tmp_path / "events.jsonl"
    fleet = BrowserFleet(2, event_log=log_path, worker_fn=_fake_task)
    fleet.start()
    try:
        assert _wait_for(lambda: fleet.alive_count() == 2)
        tasks = [(f"d{i}.dev", 1, 10, f"https://d{i}.dev/") for i in range(4)]
        mapped = fleet.map_tasks(tasks, threading.Event())
        assert mapped is not None
        assert [r[0]["domain"] for r in mapped] == [f"d{i}.dev" for i in range(4)]
        # graceful shrink: excess worker exits after its current page
        fleet.resize(1)
        assert _wait_for(lambda: fleet.alive_count() == 1)
        # grow again: new workers spawn and take queued work
        fleet.resize(3)
        assert _wait_for(lambda: fleet.alive_count() == 3)
        events = [json.loads(line) for line in log_path.read_text().splitlines()]
        resized = [e for e in events if e["event"] == "browser.resized"]
        assert any(e["old"] == 2 and e["new"] == 1 for e in resized)
        # kill a worker: supervisor respawns it and records the event
        victim_index, victim_pid = next(iter(fleet.worker_pids().items()))
        os.kill(victim_pid, signal.SIGKILL)
        assert _wait_for(
            lambda: log_path.exists() and "browser.respawned" in log_path.read_text()
        )
        respawned = [
            json.loads(line)
            for line in log_path.read_text().splitlines()
            if "browser.respawned" in line
        ]
        assert respawned
        assert respawned[-1]["index"] == victim_index
        assert _wait_for(lambda: fleet.alive_count() == 3)
    finally:
        fleet.shutdown(timeout=5)
    assert fleet.alive_count() == 0


def _stuck_task(task: tuple[str, int, int, str | None]) -> list[dict[str, Any]]:
    if task[0] == "stuck.dev":
        time.sleep(30)
    return [{"domain": task[0], "url": task[3] or "", "emails": []}]


def test_stuck_worker_recycled_and_batch_abandoned(tmp_path: Path) -> None:
    log_path = tmp_path / "events.jsonl"
    fleet = BrowserFleet(
        1, event_log=log_path, worker_fn=_stuck_task, heartbeat_timeout=2.0
    )
    fleet.start()
    outcome: dict[str, Any] = {}
    try:
        assert _wait_for(lambda: fleet.alive_count() == 1)
        worker_thread = threading.Thread(
            target=lambda: outcome.__setitem__(
                "mapped",
                fleet.map_tasks(
                    [("stuck.dev", 1, 10, "https://stuck.dev/")], threading.Event()
                ),
            )
        )
        worker_thread.start()
        assert _wait_for(
            lambda: (
                log_path.exists() and "browser.worker_recycled" in log_path.read_text()
            )
        )
        worker_thread.join(timeout=15)
        assert not worker_thread.is_alive()
        assert outcome.get("mapped") is None
        assert _wait_for(lambda: fleet.alive_count() == 1)
    finally:
        fleet.shutdown(timeout=5)


def test_humanise_scrolls_and_dwell_within_ranges() -> None:
    import random

    from walkcroc.slices.browser_walk.visit import _humanise

    class FakePage:
        def __init__(self) -> None:
            self.evaluated: list[str] = []
            self.waits: list[int] = []

        def evaluate(self, expr: str) -> None:
            self.evaluated.append(expr)

        def wait_for_timeout(self, ms: int) -> None:
            self.waits.append(ms)

    page = FakePage()
    _humanise(page, random.Random(42))
    assert len(page.evaluated) >= 1
    assert len(page.evaluated) <= 3
    assert all(e.startswith("window.scrollBy(0, ") for e in page.evaluated)
    assert all(200 <= w <= 700 for w in page.waits)


def test_retryable_excludes_timeout_and_proxy_only() -> None:
    from walkcroc.slices.browser_walk import _all_retryable

    assert _all_retryable([{"error": "Timeout 30000ms exceeded"}])
    assert _all_retryable([{"error": "proxy_unavailable"}])
    assert not _all_retryable([{"error": "proxy_unavailable"}, {"emails": []}])
    assert not _all_retryable([])


def test_resize_down_terminates_excess_workers() -> None:
    from walkcroc.daemon.browser_fleet import BrowserFleet

    fleet = BrowserFleet(4, worker_fn=lambda _task: [])
    fleet.start()
    try:
        assert fleet.alive_count() == 4
        fleet.resize(2)
        assert fleet.alive_count() == 2
        assert len(fleet.worker_pids()) == 2
        fleet.resize(3)
        assert fleet.alive_count() == 3
    finally:
        fleet.shutdown()
