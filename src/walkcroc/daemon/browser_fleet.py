"""Persistent browser fleet: daemon-owned workers pulling queued pages."""

from __future__ import annotations

import multiprocessing as mp
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import suppress
from multiprocessing.process import BaseProcess
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Event as MpEvent
from pathlib import Path
from typing import Any, Protocol, cast

from walkcroc.daemon import lifecycle
from walkcroc.slices.browser_walk import BrowserLike

Task = tuple[str, ...]
WorkerFn = Callable[[Task], list[dict[str, Any]]]


class _Target(Protocol):
    value: int


def _close_fds(fds: tuple[int, ...]) -> None:
    import os

    for fd in fds:
        with suppress(OSError):
            os.close(fd)


def _run_browser_task(
    browser: BrowserLike,
    task: tuple[Any, ...],
    proxy_url: str | None,
    seed: int,
) -> list[dict[str, Any]]:
    from walkcroc.slices.browser_walk import deep_walk

    items = list(task)
    domain = str(items[0])
    capture = items[4] if len(items) > 4 else None
    capture_dir = Path(capture) if capture else None
    start_url = items[3] if isinstance(items[3], str) else None
    if proxy_url:
        from walkcroc.kernel.fetch.proxyguard import probe_endpoint

        if not probe_endpoint(proxy_url, timeout=1.0):
            return [
                {
                    "domain": domain,
                    "url": start_url or f"https://{domain}/",
                    "attempts": 0,
                    "errors": ["proxy_unavailable"],
                    "error": "proxy_unavailable",
                    "emails": [],
                }
            ]
    try:
        return deep_walk(
            browser,
            domain,
            int(items[1]),
            int(items[2]),
            None,
            start_url,
            seed=seed,
            capture_dir=capture_dir,
        )
    except Exception as e:
        return [
            {
                "domain": domain,
                "url": start_url or f"https://{domain}/",
                "attempts": 2,
                "errors": [str(e)[:200]],
                "error": str(e)[:200],
                "emails": [],
            }
        ]


def _real_worker_loop(
    index: int,
    task_q: Queue[Any],
    result_q: Queue[Any],
    target: _Target,
    shutdown: MpEvent,
    close_fds: tuple[int, ...] = (),
    proxy_url: str | None = None,
    seed: int = 0,
    profile: dict[str, Any] | None = None,
) -> None:
    _close_fds(close_fds)
    from walkcroc.slices.browser_walk import open_browser

    cm = open_browser(proxy_url, profile)
    browser = cm.__enter__()
    while not shutdown.is_set():
        if index >= int(target.value):
            break
        item = None
        with suppress(Exception):
            item = task_q.get(timeout=0.5)
        if item is None:
            continue
        batch_id, seq, task = item
        recs = _run_browser_task(browser, task, proxy_url, seed)
        result_q.put((batch_id, seq, index, recs))
    with suppress(Exception):
        cm.__exit__(None, None, None)


def _fake_worker_loop(
    index: int,
    task_q: Queue[Any],
    result_q: Queue[Any],
    target: _Target,
    shutdown: MpEvent,
    worker_fn: WorkerFn,
    close_fds: tuple[int, ...] = (),
    seed: int = 0,
    profile: dict[str, Any] | None = None,
) -> None:
    del seed, profile
    _close_fds(close_fds)
    while not shutdown.is_set():
        if index >= int(target.value):
            break
        item = None
        with suppress(Exception):
            item = task_q.get(timeout=0.5)
        if item is None:
            continue
        batch_id, seq, task = item
        result_q.put((batch_id, seq, index, worker_fn(task)))


class BrowserFleet:
    """Long-lived browser workers supervised by the daemon."""

    def __init__(
        self,
        size: int,
        event_log: Path | None = None,
        worker_fn: WorkerFn | None = None,
        heartbeat_timeout: float = 180.0,
    ) -> None:
        self._ctx = mp.get_context("fork")
        self._task_q: Queue[Any] = self._ctx.Queue()
        self._result_q: Queue[Any] = self._ctx.Queue()
        self._target: _Target = cast(_Target, self._ctx.Value("i", max(1, size)))
        self._shutdown: MpEvent = self._ctx.Event()
        self._worker_fn = worker_fn
        self._event_log = event_log
        self._workers: dict[int, BaseProcess] = {}
        self._spawned_at: dict[int, float] = {}
        self._lock = threading.Lock()
        self._monitor: threading.Thread | None = None
        self._unavailable = False
        self._fast_failures: dict[int, int] = {}
        self._close_fds: tuple[int, ...] = ()
        self._proxies: list[dict[str, str]] = []
        self._profiles: list[dict[str, Any]] = []
        self._generations: dict[int, int] = {}
        self._counted_dead: dict[int, int] = {}
        self._last_result_at: dict[int, float] = {}
        self._inflight = False
        self._recycle_seq = 0
        self.heartbeat_timeout = heartbeat_timeout
        self._next_respawn: dict[int, float] = {}

    def set_profiles(self, profiles: list[dict[str, Any]]) -> None:
        self._profiles = list(profiles)

    def set_proxies(self, endpoints: list[dict[str, str]]) -> None:
        self._proxies = list(endpoints)

    def proxy_stats(self) -> dict[str, Any]:
        from walkcroc.kernel.fetch.proxyguard import healthy_aliases

        return {
            "configured": len(self._proxies),
            "healthy": healthy_aliases(self._proxies) if self._proxies else [],
        }

    def set_close_fds(self, fds: list[int]) -> None:
        self._close_fds = tuple(fds)

    def start(self) -> None:
        with self._lock:
            for index in range(int(self._target.value)):
                self._spawn(index)
        self._monitor = threading.Thread(target=self._monitor_loop, daemon=True)
        self._monitor.start()

    def _spawn(self, index: int) -> None:
        generation = self._generations.get(index, 0) + 1
        self._generations[index] = generation
        profile = (
            self._profiles[index % len(self._profiles)] if self._profiles else None
        )
        prof_seed = profile.get("seed") if profile else None
        if isinstance(prof_seed, int):
            seed = prof_seed * 1000 + generation
        else:
            seed = index * 100_000 + generation
        proxy_url = None
        if self._proxies:
            entry = self._proxies[index % len(self._proxies)]
            proxy_url = entry.get("url") or None
        if self._worker_fn is None:
            proc = self._ctx.Process(
                target=_real_worker_loop,
                args=(
                    index,
                    self._task_q,
                    self._result_q,
                    self._target,
                    self._shutdown,
                    self._close_fds,
                    proxy_url,
                    seed,
                    profile,
                ),
                daemon=True,
            )
        else:
            proc = self._ctx.Process(
                target=_fake_worker_loop,
                args=(
                    index,
                    self._task_q,
                    self._result_q,
                    self._target,
                    self._shutdown,
                    self._worker_fn,
                    self._close_fds,
                    seed,
                    self._profiles[index % len(self._profiles)]
                    if self._profiles
                    else None,
                ),
                daemon=True,
            )
        proc.start()
        self._counted_dead.pop(index, None)
        self._workers[index] = proc
        self._spawned_at[index] = time.time()

    def resize(self, size: int) -> dict[str, int]:
        size = max(1, size)
        with self._lock:
            old = int(self._target.value)
            self._target.value = size
            if size > old:
                for index in range(old, size):
                    if (
                        index not in self._workers
                        or not self._workers[index].is_alive()
                    ):
                        self._spawn(index)
            if self._event_log is not None and size != old:
                lifecycle.append_event(
                    self._event_log,
                    "browser.resized",
                    {"old": old, "new": size},
                )
            return {"old": old, "new": size}

    def stats(self) -> dict[str, Any]:
        return {
            "target": int(self._target.value),
            "alive": self.alive_count(),
            "unavailable": self._unavailable,
            "proxies": self.proxy_stats(),
        }

    def alive_count(self) -> int:
        with self._lock:
            return sum(1 for p in self._workers.values() if p.is_alive())

    def worker_pids(self) -> dict[int, int]:
        with self._lock:
            return {
                i: int(p.pid)
                for i, p in self._workers.items()
                if p.is_alive() and p.pid
            }

    def map_tasks(
        self,
        tasks: Sequence[Task],
        stop: threading.Event,
    ) -> list[list[dict[str, Any]]] | None:
        if self._unavailable or not tasks:
            return None
        if self._proxies:
            from walkcroc.kernel.fetch.proxyguard import has_healthy_proxy

            if not has_healthy_proxy(self._proxies):
                return None
        batch_id = uuid.uuid4().hex
        for seq, task in enumerate(tasks):
            self._task_q.put((batch_id, seq, task))
        collected = self._collect(batch_id, len(tasks), stop)
        if collected is None:
            return None
        return [collected[i] for i in range(len(tasks))]

    def _collect(
        self, batch_id: str, count: int, stop: threading.Event
    ) -> dict[int, list[dict[str, Any]]] | None:
        collected: dict[int, list[dict[str, Any]]] = {}
        recycle_seq = self._recycle_seq
        self._inflight = True
        try:
            while len(collected) < count:
                if stop.is_set() or self._recycle_seq != recycle_seq:
                    return None
                try:
                    got_batch, seq, worker_index, recs = self._result_q.get(timeout=0.2)
                except Exception:
                    if not self.worker_pids():
                        self._unavailable = True
                    continue
                self._last_result_at[int(worker_index)] = time.time()
                if got_batch == batch_id:
                    collected[int(seq)] = recs
        finally:
            self._inflight = False
        return collected

    def _monitor_loop(self) -> None:
        while not self._shutdown.is_set():
            with self._lock:
                for index, proc in list(self._workers.items()):
                    self._check_worker(index, proc)
            self._shutdown.wait(1.0)

    def _check_worker(self, index: int, proc: BaseProcess) -> None:
        if proc.is_alive():
            self._maybe_recycle(index, proc)
            return
        if index >= int(self._target.value):
            return
        age = time.time() - self._spawned_at.get(index, 0)
        if age < 2.0:
            return
        if age < 30.0 and self._counted_dead.get(index) != proc.pid:
            self._note_fast_death(index, proc)
            return
        if time.time() < self._next_respawn.get(index, 0.0):
            return
        self._fast_failures[index] = 0
        self._spawn(index)
        if self._event_log is not None:
            lifecycle.append_event(
                self._event_log,
                "browser.respawned",
                {"index": index, "pid": self._workers[index].pid},
            )

    def _maybe_recycle(self, index: int, proc: BaseProcess) -> None:
        last = self._last_result_at.get(index, self._spawned_at.get(index, 0.0))
        stale = (
            self._inflight and last > 0 and time.time() - last > self.heartbeat_timeout
        )
        if not stale:
            return
        proc.terminate()
        proc.join(timeout=2)
        self._recycle_seq += 1
        self._spawn(index)
        if self._event_log is not None:
            lifecycle.append_event(
                self._event_log,
                "browser.worker_recycled",
                {"index": index, "pid": self._workers[index].pid},
            )

    def _note_fast_death(self, index: int, proc: BaseProcess) -> None:
        self._counted_dead[index] = int(proc.pid or -1)
        self._fast_failures[index] = self._fast_failures.get(index, 0) + 1
        delay = min(30.0, 2.0 ** self._fast_failures[index])
        self._next_respawn[index] = time.time() + delay
        if self._fast_failures[index] >= 3:
            self._unavailable = True

    def shutdown(self, timeout: float = 5.0) -> None:
        self._shutdown.set()
        with self._lock:
            procs = list(self._workers.values())
        for proc in procs:
            proc.join(timeout=timeout)
        for proc in procs:
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=2)
        if self._monitor is not None:
            self._monitor.join(timeout=2)
            self._monitor = None
