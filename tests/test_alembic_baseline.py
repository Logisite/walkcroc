"""Alembic baseline reproduces kernel schema v2 exactly (expand step)."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from walkcroc.kernel import migrate as schema_migrate
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graphdb import GraphDB

REPO_ROOT = Path(__file__).resolve().parents[1]


def _shape(db_path: Path) -> dict[str, object]:
    conn = sqlite3.connect(db_path)
    try:
        tables = sorted(
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
            )
        )
        shape: dict[str, object] = {}
        for table in tables:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
            idx: dict[str, list[str]] = {}
            for row in conn.execute(f"PRAGMA index_list({table})"):
                if row[3] != "c":
                    continue
                cols_idx = [r[2] for r in conn.execute(f"PRAGMA index_info({row[1]})")]
                idx[str(row[1])] = cols_idx
            shape[table] = {"columns": cols, "indexes": idx}
        return shape
    finally:
        conn.close()


def _alembic(out: Path, *args: str) -> None:
    env = {**os.environ, "WALKCROC_OUT_DIR": str(out)}
    subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=REPO_ROOT,
        env=env,
        check=True,
        capture_output=True,
        timeout=120,
    )


def test_alembic_baseline_matches_kernel_schema(tmp_path: Path) -> None:
    alembic_out = tmp_path / "alembic-data"
    _alembic(alembic_out, "upgrade", "head")
    kernel_out = tmp_path / "kernel-data"
    Frontier(kernel_out / "frontier.db").close()
    GraphDB(kernel_out / "graph.db").close()
    schema_migrate.migrate(kernel_out)
    assert _shape(alembic_out / "frontier.db") == _shape(kernel_out / "frontier.db")
    assert _shape(alembic_out / "graph.db") == _shape(kernel_out / "graph.db")
    _alembic(alembic_out, "downgrade", "base")
    for name in ("frontier.db", "graph.db"):
        remaining = set(_shape(alembic_out / name))
        assert remaining <= {"alembic_version"}, remaining
