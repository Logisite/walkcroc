"""Schema migrator: snapshot, version, repair-backfill, count verification."""

from __future__ import annotations

import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graphdb import GraphDB

SCHEMA_VERSION = 2
FRONTIER_TABLES = ("domains", "visited", "queued_urls")
GRAPH_TABLES = ("nodes", "edges")


_COUNT_QUERIES = {
    "domains": "SELECT COUNT(*) FROM domains",
    "visited": "SELECT COUNT(*) FROM visited",
    "queued_urls": "SELECT COUNT(*) FROM queued_urls",
    "nodes": "SELECT COUNT(*) FROM nodes",
    "edges": "SELECT COUNT(*) FROM edges",
}


def table_counts(db_path: Path, tables: tuple[str, ...]) -> dict[str, int]:
    counts: dict[str, int] = {}
    if not db_path.exists():
        return dict.fromkeys(tables, 0)
    conn = sqlite3.connect(db_path)
    try:
        for table in tables:
            row = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if row and row[0]:
                found = conn.execute(_COUNT_QUERIES[table]).fetchone()
                counts[table] = int(found[0]) if found else 0
            else:
                counts[table] = 0
    finally:
        conn.close()
    return counts


def schema_version(db_path: Path) -> int:
    if not db_path.exists():
        return 0
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error:
        return 0
    finally:
        conn.close()


def _snapshot_db(src: Path, dest: Path) -> None:
    if not src.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(src)
    target = sqlite3.connect(dest)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def snapshot(out_dir: Path) -> Path:
    stamp = time.strftime("%Y%m%d%H%M%S")
    backup = out_dir / "backups" / stamp
    backup.mkdir(parents=True, exist_ok=True)
    _snapshot_db(out_dir / "frontier.db", backup / "frontier.db")
    _snapshot_db(out_dir / "graph.db", backup / "graph.db")
    for name in ("browser_queue.jsonl", "failures.jsonl", "state.json"):
        src = out_dir / name
        if src.exists():
            shutil.copyfile(src, backup / name)
    return backup


def restore_snapshot(snapshot_dir: Path, out_dir: Path) -> None:
    for name in (
        "frontier.db",
        "graph.db",
        "browser_queue.jsonl",
        "failures.jsonl",
        "state.json",
    ):
        src = Path(snapshot_dir) / name
        if src.exists():
            shutil.copyfile(src, Path(out_dir) / name)


def _set_version(db_path: Path, version: int) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_meta "
            "(key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO schema_meta(key, value) VALUES ('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(version),),
        )
        conn.commit()
    finally:
        conn.close()


def _repair_graph(db_path: Path) -> int:
    repaired = 0
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute("SELECT id, props FROM nodes").fetchall()
        for node_id, props in rows:
            valid = True
            try:
                import json

                json.loads(props or "{}")
            except Exception:
                valid = False
            if not valid:
                conn.execute("UPDATE nodes SET props='{}' WHERE id=?", (node_id,))
                repaired += 1
        conn.commit()
    finally:
        conn.close()
    return repaired


def _repair_frontier(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(
            "UPDATE domains SET status='pending' "
            "WHERE status NOT IN ('pending','done','failed','partial')"
        )
        conn.commit()
        return int(cur.rowcount or 0)
    finally:
        conn.close()


def migrate(out_dir: Path, snap: bool = True) -> dict[str, Any]:
    out_dir = Path(out_dir)
    frontier_path = out_dir / "frontier.db"
    graph_path = out_dir / "graph.db"
    before = {
        "frontier": table_counts(frontier_path, FRONTIER_TABLES),
        "graph": table_counts(graph_path, GRAPH_TABLES),
    }
    needs_frontier = schema_version(frontier_path) < SCHEMA_VERSION
    needs_graph = schema_version(graph_path) < SCHEMA_VERSION
    snapshot_dir: Path | None = None
    repaired = {"graph_nodes": 0, "frontier_domains": 0}
    if needs_frontier or needs_graph:
        if snap:
            snapshot_dir = snapshot(out_dir)
        if needs_graph:
            GraphDB(graph_path).close()
            repaired["graph_nodes"] = _repair_graph(graph_path)
            _set_version(graph_path, SCHEMA_VERSION)
        if needs_frontier:
            Frontier(frontier_path).close()
            repaired["frontier_domains"] = _repair_frontier(frontier_path)
            _set_version(frontier_path, SCHEMA_VERSION)
    after = {
        "frontier": table_counts(frontier_path, FRONTIER_TABLES),
        "graph": table_counts(graph_path, GRAPH_TABLES),
    }
    return {
        "version": SCHEMA_VERSION,
        "before": before,
        "after": after,
        "repaired": repaired,
        "snapshot": str(snapshot_dir) if snapshot_dir else None,
        "migrated": bool(needs_frontier or needs_graph),
    }
