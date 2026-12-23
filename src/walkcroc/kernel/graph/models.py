"""Graph store models (nodes and edges)."""

from __future__ import annotations

from sqlalchemy import Float, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class FrontierBase(DeclarativeBase):
    pass


class GraphBase(DeclarativeBase):
    pass


class Node(GraphBase):
    __tablename__ = "nodes"
    __table_args__ = (
        UniqueConstraint("kind", "label"),
        Index("idx_nodes_kind", "kind"),
        Index("idx_nodes_first_seen", "first_seen"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    props: Mapped[str] = mapped_column(Text, nullable=False, server_default="{}")
    first_seen: Mapped[float] = mapped_column(Float, nullable=False)
    last_seen: Mapped[float] = mapped_column(Float, nullable=False)


class Edge(GraphBase):
    __tablename__ = "edges"
    __mapper_args__ = {"primary_key": ["src", "dst", "rel"]}
    __table_args__ = (
        UniqueConstraint("src", "dst", "rel"),
        Index("idx_edges_src", "src", "rel"),
        Index("idx_edges_dst", "dst", "rel"),
    )

    src: Mapped[int] = mapped_column(Integer, nullable=False)
    dst: Mapped[int] = mapped_column(Integer, nullable=False)
    rel: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    ts: Mapped[float] = mapped_column(Float, nullable=False)


class GraphSchemaMeta(GraphBase):
    __tablename__ = "schema_meta"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
