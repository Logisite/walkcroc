"""Read-only snapshots of daemon state for the loopback API."""

from __future__ import annotations

import json
import time
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB

if TYPE_CHECKING:
    from walkcroc.daemon.api.live import DaemonState


def _recent_failures(out_dir: Path, limit: int = 20) -> list[dict[str, Any]]:
    path = out_dir / "failures.jsonl"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]
    out: list[dict[str, Any]] = []
    for line in lines:
        with suppress(Exception):
            loaded: object = json.loads(line)
            if isinstance(loaded, dict):
                out.append(cast(dict[str, Any], loaded))
    return out


def spec_summaries(
    state: DaemonState, snap_state: dict[str, Any]
) -> list[dict[str, Any]]:
    if state.specs_registry is None:
        return []
    metrics = cast(dict[str, Any], snap_state.get("metrics") or {})
    out: list[dict[str, Any]] = []
    for spec in state.specs_registry.snapshot():
        entry = spec.to_dict()
        entry.update(metrics.get(f"spec:{spec.name}", {}))
        out.append(entry)
    return out


def snapshot(state: DaemonState) -> dict[str, Any]:
    frontier = state.frontier or Frontier(state.out_dir / "frontier.db")
    graph = state.graph or GraphDB(state.out_dir / "graph.db")
    snap_state: dict[str, Any] = {}
    state_path = state.out_dir / "state.json"
    if state_path.exists():
        with suppress(Exception):
            loaded: object = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                snap_state = cast(dict[str, Any], loaded)
    queue_path = state.out_dir / "browser_queue.jsonl"
    queued = (
        len(queue_path.read_text(errors="ignore").splitlines())
        if queue_path.exists()
        else 0
    )
    heartbeat_age = None
    heartbeat_path = state.out_dir / "heartbeat"
    if heartbeat_path.exists():
        heartbeat_age = round(time.time() - heartbeat_path.stat().st_mtime, 3)
    return {
        "phase": state.phase,
        "service": "walkcroc",
        "mode": state.mode,
        "uptime_s": round(time.time() - state.started_at, 3),
        "specs": spec_summaries(state, snap_state),
        "quanta": snap_state.get("metrics", {}),
        "heartbeat_age_s": heartbeat_age,
        "last_checkpoint": snap_state.get("updated_at"),
        "config_version": state.config_version,
        "restart_required": state.restart_required,
        "fleet": state.fleet.stats() if state.fleet is not None else None,
        "browser_drain": state.browser_drain,
        "rerank": state.rerank,
        "frontier": frontier.stats(),
        "graph": graph.stats(),
        "state": snap_state,
        "browser_queue_len": queued,
        "recent_failures": _recent_failures(state.out_dir),
    }
