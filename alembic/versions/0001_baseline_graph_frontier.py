"""Baseline schema: graph nodes/edges + frontier domains/visited.

Revision ID: 0001
Revises:
Create Date: 2026-12-09
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "nodes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("label", sa.Text, nullable=False),
        sa.Column("props", sa.Text, nullable=False, server_default="{}"),
        sa.Column("first_seen", sa.Float, nullable=False),
        sa.Column("last_seen", sa.Float, nullable=False),
        sa.UniqueConstraint("kind", "label", name="uq_nodes_kind_label"),
    )
    op.create_table(
        "edges",
        sa.Column("src", sa.Integer, nullable=False),
        sa.Column("dst", sa.Integer, nullable=False),
        sa.Column("rel", sa.Text, nullable=False),
        sa.Column("source", sa.Text, nullable=False, server_default=""),
        sa.Column("ts", sa.Float, nullable=False),
        sa.UniqueConstraint("src", "dst", "rel", name="uq_edges_src_dst_rel"),
    )
    op.create_index("idx_edges_src", "edges", ["src", "rel"])
    op.create_index("idx_edges_dst", "edges", ["dst", "rel"])
    op.create_index("idx_nodes_kind", "nodes", ["kind"])

    op.create_table(
        "domains",
        sa.Column("domain", sa.Text, primary_key=True),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("pages", sa.Integer, nullable=False, server_default="0"),
        sa.Column("emails_found", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated_at", sa.Float, nullable=False, server_default="0"),
    )
    op.create_table(
        "visited",
        sa.Column("url_hash", sa.Text, primary_key=True),
        sa.Column("url", sa.Text, nullable=False),
        sa.Column("domain", sa.Text, nullable=False),
        sa.Column("status", sa.Integer),
        sa.Column("fetched_at", sa.Float, nullable=False),
    )
    op.create_index("idx_visited_domain", "visited", ["domain"])


def downgrade() -> None:
    op.drop_table("visited")
    op.drop_table("domains")
    op.drop_table("edges")
    op.drop_table("nodes")
