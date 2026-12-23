"""Supervisor: registered process groups, config watcher, stop report."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any

from walkcroc.daemon import lifecycle

try:
    from watchfiles import watch as _watch_files
except Exception:  # pragma: no cover
    _watch_files = None  # type: ignore[assignment]  # optional watchfiles import
from walkcroc.daemon.config_file import apply_to_config, load_config_file
from walkcroc.kernel.config import CrawlConfig


class Supervisor:
    def __init__(self, stop: threading.Event) -> None:
        self.stop = stop
        self._procs: set[subprocess.Popen[str]] = set()
        self._hooks: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    def on_shutdown(self, hook: Callable[[], None]) -> None:
        self._hooks.append(hook)

    def register(self, proc: subprocess.Popen[str]) -> None:
        with self._lock:
            self._procs.add(proc)

    def unregister(self, proc: subprocess.Popen[str]) -> None:
        with self._lock:
            self._procs.discard(proc)

    def registered(self) -> list[subprocess.Popen[str]]:
        with self._lock:
            return [p for p in self._procs if p.poll() is None]

    def run(self, argv: list[str], timeout: float) -> int:
        """Spawn a tracked child, wait for it, and return its exit code."""
        proc = subprocess.Popen(
            argv,
            start_new_session=True,
            text=True,
        )
        self.register(proc)
        try:
            return proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.terminate()
            return -1
        finally:
            self.unregister(proc)

    @staticmethod
    def _signal_group(proc: subprocess.Popen[str], sig: signal.Signals) -> None:
        try:
            pgid = os.getpgid(proc.pid)
        except ProcessLookupError:
            return
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, sig)

    def terminate_all(self, timeout: float = 10.0) -> dict[str, Any]:
        for hook in self._hooks:
            with suppress(Exception):
                hook()
        procs = self.registered()
        terminated: list[int] = []
        killed: list[int] = []
        for proc in procs:
            self._signal_group(proc, signal.SIGTERM)
        deadline = time.time() + timeout
        for proc in procs:
            remaining = max(0.1, deadline - time.time())
            try:
                proc.wait(timeout=remaining)
                terminated.append(proc.pid)
            except subprocess.TimeoutExpired:
                self._signal_group(proc, signal.SIGKILL)
                with suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5)
                killed.append(proc.pid)
        survivors = [p.pid for p in procs if p.poll() is None]
        with self._lock:
            self._procs = {p for p in self._procs if p.poll() is None}
        return {
            "terminated": terminated,
            "killed": killed,
            "survivors": survivors,
        }


class ConfigWatcher:
    def __init__(
        self,
        path: Path,
        cfg: CrawlConfig,
        event_log: Path,
        stop: threading.Event,
        interval: float = 0.5,
        on_applied: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.path = Path(path)
        self.cfg = cfg
        self.event_log = Path(event_log)
        self.stop = stop
        self.interval = interval
        self._on_applied = on_applied
        self._thread: threading.Thread | None = None
        self._mtime: float | None = None
        self._pending_mtime: float | None = None
        self._pending_since: float = 0.0

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def join(self, timeout: float = 5.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def poll_once(self) -> dict[str, Any]:
        """One watcher pass; returns the classified change report."""
        if not self.path.exists():
            return {"applied": {}, "restart_required": [], "errors": []}
        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return {"applied": {}, "restart_required": [], "errors": []}
        now = time.time()
        if mtime != self._pending_mtime:
            self._pending_mtime = mtime
            self._pending_since = now
            return {"applied": {}, "restart_required": [], "errors": []}
        if now - self._pending_since < 1.0:
            return {"applied": {}, "restart_required": [], "errors": []}
        self._mtime = mtime
        classified = load_config_file(self.path)
        if classified.errors:
            lifecycle.append_event(
                self.event_log,
                "config.reload_failed",
                {"detail": "; ".join(classified.errors)[:500]},
            )
            return {
                "applied": {},
                "restart_required": classified.restart_required,
                "errors": classified.errors,
            }
        changed = apply_to_config(self.cfg, classified.applicable)
        if self._on_applied is not None and (changed or classified.restart_required):
            self._on_applied(
                {
                    "changed": changed,
                    "restart_required": classified.restart_required,
                }
            )
        lifecycle.append_event(
            self.event_log,
            "config.reloaded",
            {
                "changed": changed,
                "restart_required": classified.restart_required,
            },
        )
        return {
            "applied": changed,
            "restart_required": classified.restart_required,
            "errors": [],
        }

    def _loop(self) -> None:
        if _watch_files is None:
            while not self.stop.wait(self.interval):
                with suppress(Exception):
                    self.poll_once()
            return
        batches = _watch_files(
            str(self.path), debounce=300, step=200, yield_on_timeout=True
        )
        for _changes in batches:
            if self.stop.is_set():
                break
            with suppress(Exception):
                self.poll_once()
