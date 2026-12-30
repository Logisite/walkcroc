"""Doctor payload: the daemon reports its own RAM/space consumption."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from walkcroc.daemon.api.live import DaemonState


def _proc_status(pid: int) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = (Path("/proc") / str(pid) / "status").read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        key, _, value = line.partition(":")
        out[key.strip()] = value.strip()
    return out


def _rss_kb(status: dict[str, str]) -> int:
    raw = status.get("VmRSS", "0 kB").split()[0]
    try:
        return int(raw)
    except ValueError:
        return 0


def _children(pid: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text(encoding="utf-8")
        except OSError:
            continue
        parts = stat.rsplit(") ", 1)[-1].split()
        if len(parts) < 2 or parts[1] != str(pid):
            continue
        child = int(entry.name)
        try:
            cmd = (
                (entry / "cmdline")
                .read_bytes()
                .replace(b"\0", b" ")
                .decode(errors="replace")[:120]
                .strip()
            )
        except OSError:
            cmd = ""
        found.append({"pid": child, "rss_kb": _rss_kb(_proc_status(child)), "cmd": cmd})
    return sorted(found, key=lambda c: -c["rss_kb"])


def _top_files(out_dir: Path, limit: int = 8) -> list[dict[str, Any]]:
    sizes: list[tuple[int, str]] = []
    if out_dir.exists():
        sizes.extend(
            (path.stat().st_size, str(path.relative_to(out_dir)))
            for path in out_dir.rglob("*")
            if path.is_file()
        )
    return [
        {"path": name, "bytes": size}
        for size, name in sorted(sizes, reverse=True)[:limit]
    ]


def doctor_payload(state: DaemonState) -> dict[str, Any]:
    pid = os.getpid()
    status = _proc_status(pid)
    out_dir = state.out_dir
    usage = shutil.disk_usage(out_dir if out_dir.exists() else Path("/"))
    return {
        "daemon": {
            "pid": pid,
            "rss_kb": _rss_kb(status),
            "threads": status.get("Threads"),
            "children": _children(pid),
        },
        "disk": {
            "free_bytes": usage.free,
            "total_bytes": usage.total,
            "out_dir": str(out_dir),
            "db_bytes": {
                "graph.db": (out_dir / "graph.db").stat().st_size
                if (out_dir / "graph.db").exists()
                else 0,
                "frontier.db": (out_dir / "frontier.db").stat().st_size
                if (out_dir / "frontier.db").exists()
                else 0,
            },
            "largest_files": _top_files(out_dir),
        },
        "phase": state.phase,
        "rerank": state.rerank,
        "browser_drain": state.browser_drain,
        "fleet": state.fleet.stats() if state.fleet is not None else None,
    }
