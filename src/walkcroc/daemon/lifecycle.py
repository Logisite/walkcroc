"""Daemon lifecycle primitives: instance lock, token, registry, events."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, TextIO, cast

_lock_guard = threading.Lock()


class AlreadyRunning(Exception):
    def __init__(self, pid: int) -> None:
        self.pid = pid
        super().__init__(f"daemon already running (pid {pid})")


class InstanceLock:
    def __init__(self, state_dir: Path) -> None:
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "daemon.lock"
        self._fh: TextIO | None = None

    def __enter__(self) -> InstanceLock:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        fh = self.path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            pid = self._read_pid(fh)
            fh.close()
            raise AlreadyRunning(pid) from None
        fh.truncate(0)
        fh.write(str(_own_pid()))
        fh.flush()
        self._fh = fh
        os.register_at_fork(after_in_child=self._close_in_child)
        return self

    def _close_in_child(self) -> None:
        """Drop the inherited lock fd in a forked child.

        flock belongs to the open file description shared by fork, so
        the child closing its copy leaves the parent's lock intact, while
        a kill -9 of the parent no longer leaves workers holding it. The
        handler stays registered for later forks and is a no-op once the
        fd is gone.
        """
        if self._fh is not None:
            fh, self._fh = self._fh, None
            with suppress(OSError):
                fh.close()

    def __exit__(self, *exc: object) -> None:
        if self._fh is not None:
            with suppress(OSError):
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
            self._fh.close()
            self._fh = None

    def fileno(self) -> int | None:
        """The locked file descriptor, for children that must not inherit it."""
        return self._fh.fileno() if self._fh is not None else None

    @staticmethod
    def _read_pid(fh: TextIO) -> int:
        with suppress(OSError, ValueError):
            fh.seek(0)
            return int(fh.read().strip() or "-1")
        return -1


def _own_pid() -> int:
    return os.getpid()


def proc_starttime(pid: int) -> str | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        rest = stat.rsplit(")", 1)[1].split()
        return rest[19] if len(rest) > 19 else None
    except Exception:
        return None


def disk_ok(path: Path, min_bytes: int) -> bool:
    import shutil

    probe = Path(path)
    target = probe if probe.exists() else probe.parent
    try:
        return shutil.disk_usage(target).free >= min_bytes
    except OSError:
        return False


def port_free(host: str, port: int) -> bool:
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def issue_token(state_dir: Path) -> str:
    token = secrets.token_urlsafe(32)
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / "daemon.token.tmp"
    tmp.write_text(token, encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(state_dir / "daemon.token")
    return token


def read_token(state_dir: Path) -> str | None:
    path = Path(state_dir) / "daemon.token"
    if not path.exists():
        return None
    token = path.read_text(encoding="utf-8").strip()
    return token or None


def clear_token(state_dir: Path) -> None:
    with suppress(FileNotFoundError):
        (Path(state_dir) / "daemon.token").unlink()


def write_service_info(state_dir: Path, info: dict[str, Any]) -> None:
    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_dir / "service.tmp"
    tmp.write_text(json.dumps(info, default=str), encoding="utf-8")
    tmp.replace(state_dir / "service.json")


def start_service(state_dir: Path, out_dir: Path, port: int) -> None:
    """Spawn a detached serve process for this state dir."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    argv = [
        sys.executable,
        "-m",
        "walkcroc.cli",
        "--state-dir",
        str(state_dir),
        "serve",
        "--out-dir",
        str(out),
        "--port",
        str(port),
    ]
    with (out / "walkcroc-daemon.log").open("a", encoding="utf-8") as log:
        subprocess.Popen(
            argv,
            start_new_session=True,
            stdout=log,
            stderr=subprocess.STDOUT,
        )


def read_service_info(state_dir: Path) -> dict[str, Any] | None:
    path = Path(state_dir) / "service.json"
    if not path.exists():
        return None
    with suppress(Exception):
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            return cast(dict[str, Any], loaded)
    return None


def clear_service_info(state_dir: Path) -> None:
    with suppress(FileNotFoundError):
        (Path(state_dir) / "service.json").unlink()


def append_event(log_path: Path, event: str, fields: dict[str, Any]) -> None:
    log_path = Path(log_path)
    entry = {"ts": time.time(), "event": event, **fields}
    with _lock_guard, suppress(OSError):
        log_path.parent.mkdir(parents=True, exist_ok=True)
        _rotate(log_path)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, default=str) + "\n")


def _rotate(log_path: Path, max_bytes: int = 10_000_000, keep: int = 3) -> None:
    if not log_path.exists() or log_path.stat().st_size < max_bytes:
        return
    for idx in range(keep, 0, -1):
        src = log_path.with_suffix(f".jsonl.{idx}")
        dst = log_path.with_suffix(f".jsonl.{idx + 1}")
        if src.exists() and idx < keep:
            src.replace(dst)
    log_path.replace(log_path.with_suffix(".jsonl.1"))


_ORPHAN_PATTERNS = ("camoufox", "camoucat", "walkcroc.cli")


def reap_orphans(state_dir: Path) -> list[int]:
    """Terminate leftovers of this instance's dead process group.

    Only processes whose group id is the pid recorded in the state's
    service registry are touched, and only when their command line names
    a daemon or browser process. Another walkcroc instance on the same
    machine (a test daemon, or a production daemon) has its own group and
    is never reaped.
    """
    info = read_service_info(state_dir)
    leader = info.get("pid") if info else None
    if not isinstance(leader, int):
        return []
    myself = os.getpid()
    reaped: list[int] = []
    for stat_file in Path("/proc").glob("[0-9]*/stat"):
        pid = pgrp = -1
        cmdline = ""
        with suppress(Exception):
            parts = stat_file.read_text(encoding="utf-8").split()
            pid, pgrp = int(parts[0]), int(parts[4])
            cmdline = (
                (stat_file.parent / "cmdline").read_bytes().decode(errors="ignore")
            )
        if pid == myself or pgrp != leader or not cmdline:
            continue
        if not any(pattern in cmdline for pattern in _ORPHAN_PATTERNS):
            continue
        with suppress(ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGTERM)
            reaped.append(pid)
    return reaped
