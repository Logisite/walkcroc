"""Orphan reaping is scoped to one instance's process group."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from walkcroc.daemon import lifecycle

_SLEEPER = "import time; time.sleep(60)"


def _sleeper() -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [sys.executable, "-c", _SLEEPER, "walkcroc.cli"],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_reap_kills_only_the_recorded_instance(tmp_path: Path) -> None:
    state = tmp_path / "state"
    mine = _sleeper()
    other = _sleeper()
    try:
        lifecycle.write_service_info(
            state, {"pid": mine.pid, "host": "127.0.0.1", "port": 0}
        )
        reaped = lifecycle.reap_orphans(state)
        assert reaped == [mine.pid]
        mine.wait(timeout=10)
        assert other.poll() is None
    finally:
        for proc in (mine, other):
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)


def test_reap_without_service_entry_does_nothing(tmp_path: Path) -> None:
    sleeper = _sleeper()
    try:
        assert lifecycle.reap_orphans(tmp_path / "state") == []
        assert sleeper.poll() is None
    finally:
        sleeper.kill()
        sleeper.wait(timeout=10)
