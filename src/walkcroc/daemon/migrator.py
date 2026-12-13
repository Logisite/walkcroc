"""Daemon-startup migrations: snapshot first, Alembic upgrade, count report."""

from __future__ import annotations

import os
import shutil
import sqlite3
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, text

HEAD = "0001"
_COUNT_QUERIES = {
    "domains": "SELECT COUNT(*) FROM domains",
    "visited": "SELECT COUNT(*) FROM visited",
    "queued_urls": "SELECT COUNT(*) FROM queued_urls",
    "nodes": "SELECT COUNT(*) FROM nodes",
    "edges": "SELECT COUNT(*) FROM edges",
}
FRONTIER_TABLES = ("domains", "visited", "queued_urls")
GRAPH_TABLES = ("nodes", "edges")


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
    backup = Path(out_dir) / "backups" / stamp
    backup.mkdir(parents=True, exist_ok=True)
    _snapshot_db(Path(out_dir) / "frontier.db", backup / "frontier.db")
    _snapshot_db(Path(out_dir) / "graph.db", backup / "graph.db")
    for name in ("browser_queue.jsonl", "failures.jsonl", "state.json"):
        src = Path(out_dir) / name
        if src.exists():
            shutil.copyfile(src, backup / name)
    return backup


def restore_snapshot(snapshot_dir: Path, out_dir: Path) -> None:
    names = (
        "frontier.db",
        "graph.db",
        "browser_queue.jsonl",
        "failures.jsonl",
        "state.json",
    )
    for name in names:
        src = Path(snapshot_dir) / name
        if src.exists():
            shutil.copyfile(src, Path(out_dir) / name)


def _counts(out_dir: Path, filename: str, tables: tuple[str, ...]) -> dict[str, int]:
    path = Path(out_dir) / filename
    if not path.exists():
        return dict.fromkeys(tables, 0)
    counts: dict[str, int] = {}
    with suppress(Exception):
        engine = create_engine(f"sqlite:///{path}")
        try:
            with engine.connect() as conn:
                existing = {
                    str(r[0])
                    for r in conn.execute(
                        text("SELECT name FROM sqlite_master WHERE type='table'")
                    ).all()
                }
                for table in tables:
                    query = _COUNT_QUERIES.get(table)
                    if table in existing and query is not None:
                        found = conn.execute(text(query)).scalar_one()
                        counts[table] = int(found)
                    else:
                        counts[table] = 0
        finally:
            engine.dispose()
    return {table: counts.get(table, 0) for table in tables}


def _db_version(path: Path) -> str | None:
    if not path.exists():
        return None
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT version_num FROM alembic_version LIMIT 1")
            ).fetchone()
        return str(row[0]) if row else None
    except Exception:
        return None
    finally:
        engine.dispose()


def run_migrations(out_dir: Path) -> dict[str, Any]:
    out = Path(out_dir)
    before = {
        "frontier": _counts(out, "frontier.db", FRONTIER_TABLES),
        "graph": _counts(out, "graph.db", GRAPH_TABLES),
    }
    needs = (
        _db_version(out / "frontier.db") != HEAD
        or _db_version(out / "graph.db") != HEAD
    )
    snapshot_dir: Path | None = None
    if needs:
        snapshot_dir = snapshot(out)
        from alembic import command
        from alembic.config import Config

        cfg = Config()
        here = Path(__file__).resolve().parent.parent
        cfg.set_main_option("script_location", str(here / "migrations"))
        previous = os.environ.get("WALKCROC_OUT_DIR")
        os.environ["WALKCROC_OUT_DIR"] = str(out)
        try:
            command.upgrade(cfg, "head")
        finally:
            if previous is None:
                os.environ.pop("WALKCROC_OUT_DIR", None)
            else:
                os.environ["WALKCROC_OUT_DIR"] = previous
    after = {
        "frontier": _counts(out, "frontier.db", FRONTIER_TABLES),
        "graph": _counts(out, "graph.db", GRAPH_TABLES),
    }
    return {
        "version": HEAD,
        "before": before,
        "after": after,
        "snapshot": str(snapshot_dir) if snapshot_dir else None,
        "migrated": needs,
    }
