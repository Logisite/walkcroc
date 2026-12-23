"""time window indexes

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23 00:34:03.944067+00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES = (
    ("visited", "idx_visited_fetched_at", "fetched_at"),
    ("nodes", "idx_nodes_first_seen", "first_seen"),
)


def _sqlite_names(kind: str) -> set[str]:
    rows = op.get_bind().execute(
        sa.text("SELECT name FROM sqlite_master WHERE type = :kind"), {"kind": kind}
    )
    return {str(row[0]) for row in rows}


def upgrade() -> None:
    tables = _sqlite_names("table")
    indexes = _sqlite_names("index")
    for table, name, column in _INDEXES:
        if table in tables and name not in indexes:
            op.create_index(name, table, [column])


def downgrade() -> None:
    indexes = _sqlite_names("index")
    for table, name, _column in _INDEXES:
        if name in indexes:
            op.drop_index(name, table_name=table)
