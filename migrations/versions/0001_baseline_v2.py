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

from walkcroc.kernel.persistence import FrontierBase, GraphBase

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _engines() -> tuple[object, object]:
    out = Path(os.environ.get("WALKCROC_OUT_DIR", "data"))
    out.mkdir(parents=True, exist_ok=True)
    return (
        create_engine(f"sqlite:///{out / 'frontier.db'}"),
        create_engine(f"sqlite:///{out / 'graph.db'}"),
    )


def upgrade() -> None:
    frontier_engine, graph_engine = _engines()
    FrontierBase.metadata.create_all(frontier_engine)  # type: ignore[arg-type]
    GraphBase.metadata.create_all(graph_engine)  # type: ignore[arg-type]


def downgrade() -> None:
    frontier_engine, graph_engine = _engines()
    GraphBase.metadata.drop_all(graph_engine)  # type: ignore[arg-type]
    FrontierBase.metadata.drop_all(frontier_engine)  # type: ignore[arg-type]
