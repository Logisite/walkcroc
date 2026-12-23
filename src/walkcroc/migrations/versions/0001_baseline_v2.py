"""baseline schema v2 for frontier and graph stores

Revision ID: 0001
Revises:
Create Date: 2026-12-13
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

from walkcroc.kernel.frontier.models import FrontierBase
from walkcroc.kernel.graph.models import GraphBase

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _engines() -> tuple[Engine, Engine]:
    out = Path(os.environ.get("WALKCROC_OUT_DIR", "data"))
    out.mkdir(parents=True, exist_ok=True)
    return (
        create_engine(f"sqlite:///{out / 'frontier.db'}"),
        create_engine(f"sqlite:///{out / 'graph.db'}"),
    )


def _repair() -> None:
    import json

    from sqlalchemy import text

    _frontier, graph_engine = _engines()
    with graph_engine.begin() as conn:
        rows = conn.execute(text("SELECT id, props FROM nodes")).fetchall()
        for node_id, props in rows:
            try:
                json.loads(props or "{}")
            except Exception:
                conn.execute(
                    text("UPDATE nodes SET props='{}' WHERE id=:id"), {"id": node_id}
                )
    frontier_engine, _graph = _engines()
    with frontier_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE domains SET status='pending' "
                "WHERE status NOT IN ('pending','done','failed','partial')"
            )
        )


def upgrade() -> None:
    frontier_engine, graph_engine = _engines()
    FrontierBase.metadata.create_all(frontier_engine)  # type: ignore[arg-type]  # sqlite Engine is a Connectable
    GraphBase.metadata.create_all(graph_engine)  # type: ignore[arg-type]  # sqlite Engine is a Connectable
    _repair()


def downgrade() -> None:
    frontier_engine, graph_engine = _engines()
    GraphBase.metadata.drop_all(graph_engine)  # type: ignore[arg-type]  # sqlite Engine is a Connectable
    FrontierBase.metadata.drop_all(frontier_engine)  # type: ignore[arg-type]  # sqlite Engine is a Connectable
