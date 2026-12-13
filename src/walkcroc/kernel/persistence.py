"""SQLAlchemy models mirroring kernel schema v2 (frontier and graph stores)."""

from __future__ import annotations

from sqlalchemy import Float, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class FrontierBase(DeclarativeBase):
    pass


class GraphBase(DeclarativeBase):
    pass


class Domain(FrontierBase):
    __tablename__ = "domains"

    domain: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="pending")
    pages: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    emails_found: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    updated_at: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")


class Visited(FrontierBase):
    __tablename__ = "visited"
    __table_args__ = (Index("idx_visited_domain", "domain"),)

    url_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    fetched_at: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")


class QueuedUrl(FrontierBase):
    __tablename__ = "queued_urls"
    __table_args__ = (
        UniqueConstraint("domain", "url_hash"),
        Index(
            "idx_queue_domain_pri",
            "domain",
            text("priority DESC"),
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    domain: Mapped[str] = mapped_column(Text, nullable=False)
    url_hash: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    depth: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class FrontierSchemaMeta(FrontierBase):
    __tablename__ = "schema_meta"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)


class Node(GraphBase):
    __tablename__ = "nodes"
    __table_args__ = (
        UniqueConstraint("kind", "label"),
        Index("idx_nodes_kind", "kind"),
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
