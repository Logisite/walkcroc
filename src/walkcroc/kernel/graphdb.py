"""Graph store: people / companies / domains / repos / accounts / emails.

SQLite-backed node+edge graph (WAL, thread-safe via a lock). Nodes are
keyed by (kind, normalised label) so the same person discovered via
GitHub, npm, and a homepage collapses into one node; edges carry the
provenance (source URL/API, timestamp) of every relationship claim.

Node types:  person | company | domain | repo | account | email | page
Edge types:  authored_commit | contributor_to | maintainer_of |
             member_of | works_at | owns_domain | publishes_package |
             found_on | reports_to | same_as_candidate | mentions

The graph is the integration point for every intel module: HTTP crawl,
GitHub, registries, DNS, HN, and archives all deposit here, and
relationship walking (graphwalk) traverses edges to discover new
people/companies/repos that no single source listed directly.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

from sqlalchemy import create_engine, func, insert, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from walkcroc.kernel.persistence import Edge, GraphBase, Node


def _norm_label(kind: str, label: str) -> str:
    lab = label.strip()
    if kind in ("email", "domain"):
        lab = lab.lower()
    if kind == "domain":
        lab = lab.removeprefix("www.").rstrip("/")
    if kind == "account":
        lab = lab.lstrip("@").lower()
    return lab


def _group_sources(
    emails: list[str],
    page_by_id: dict[int, str],
    email_by_id: dict[int, str],
    edge_rows: Sequence[tuple[Any, ...]],
) -> dict[str, list[str]]:
    sources: dict[str, list[str]] = {email: [] for email in emails}
    for dst, src in edge_rows:
        email = email_by_id.get(int(dst))
        page_url = page_by_id.get(int(src))
        if email is None or page_url is None:
            continue
        bucket = sources.setdefault(email, [])
        if page_url not in bucket:
            bucket.append(page_url)
    for bucket in sources.values():
        bucket.sort()
    return sources


class GraphDB:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._engine: Engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"timeout": 30, "check_same_thread": False},
        )
        with self._engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA synchronous=NORMAL"))
            conn.commit()
        GraphBase.metadata.create_all(self._engine)

    # -- nodes ------------------------------------------------------------
    def upsert_node(
        self, kind: str, label: str, props: dict[str, Any] | None = None
    ) -> int:
        lab = _norm_label(kind, label)
        now = time.time()
        with self._lock, Session(self._engine) as session:
            node = (
                session.execute(
                    select(Node).where(Node.kind == kind, Node.label == lab)
                )
                .scalars()
                .first()
            )
            if node is None:
                node = Node(
                    kind=kind,
                    label=lab,
                    props=json.dumps(props or {}),
                    first_seen=now,
                    last_seen=now,
                )
                session.add(node)
                session.flush()
                node_id = int(node.id)
            else:
                merged: dict[str, Any] = {
                    **json.loads(node.props or "{}"),
                    **(props or {}),
                }
                node.props = json.dumps(merged)
                node.last_seen = now
                node_id = int(node.id)
            session.commit()
            return node_id

    def node_id(self, kind: str, label: str) -> int | None:
        lab = _norm_label(kind, label)
        with self._lock, Session(self._engine) as session:
            row = session.execute(
                select(Node.id).where(Node.kind == kind, Node.label == lab)
            ).fetchone()
        return int(row[0]) if row else None

    def node(self, node_id: int) -> dict[str, Any] | None:
        with self._lock, Session(self._engine) as session:
            row = session.execute(
                select(Node.id, Node.kind, Node.label, Node.props).where(
                    Node.id == node_id
                )
            ).fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "kind": row[1],
            "label": row[2],
            "props": json.loads(row[3] or "{}"),
        }

    # -- edges ------------------------------------------------------------
    def add_edge(
        self,
        src_kind: str,
        src_label: str,
        rel: str,
        dst_kind: str,
        dst_label: str,
        source: str = "",
    ) -> tuple[int, int]:
        s = self.upsert_node(src_kind, src_label)
        d = self.upsert_node(dst_kind, dst_label)
        with self._lock, Session(self._engine) as session:
            session.execute(
                insert(Edge)
                .prefix_with("OR IGNORE")
                .values(src=s, dst=d, rel=rel, source=source, ts=time.time())
            )
            session.commit()
        return s, d

    def neighbors(
        self, node_id: int, rel: str | None = None, direction: str = "out"
    ) -> list[dict[str, Any]]:
        """Neighbour nodes via outgoing (out), incoming (in), or both edges."""
        rows: list[tuple[Any, ...]] = []
        with self._lock, Session(self._engine) as session:
            if direction in ("out", "both"):
                stmt = (
                    select(Node.id, Node.kind, Node.label, Node.props, Edge.rel)
                    .join(Node, Node.id == Edge.dst)
                    .where(Edge.src == node_id)
                )
                if rel:
                    stmt = stmt.where(Edge.rel == rel)
                rows.extend(session.execute(stmt).all())
            if direction in ("in", "both"):
                stmt_in = (
                    select(Node.id, Node.kind, Node.label, Node.props, Edge.rel)
                    .join(Node, Node.id == Edge.src)
                    .where(Edge.dst == node_id)
                )
                if rel:
                    stmt_in = stmt_in.where(Edge.rel == rel)
                rows.extend(session.execute(stmt_in).all())
        return [
            {
                "id": r[0],
                "kind": r[1],
                "label": r[2],
                "props": json.loads(r[3] or "{}"),
                "rel": r[4],
            }
            for r in rows
        ]

    # -- convenience queries ------------------------------------------------
    def emails_for_domain(self, domain: str) -> list[dict[str, Any]]:
        """Email nodes whose domain part matches (exact or subdomain)."""
        dom = _norm_label("domain", domain)
        with self._lock, Session(self._engine) as session:
            rows = session.execute(
                select(Node.id, Node.label, Node.props).where(Node.kind == "email")
            ).all()
        out: list[dict[str, Any]] = []
        for nid, label, props in rows:
            host = label.partition("@")[2]
            if host == dom or host.endswith("." + dom):
                out.append(
                    {"id": nid, "email": label, "props": json.loads(props or "{}")}
                )
        return out

    def export_emails(self) -> list[dict[str, Any]]:
        """All email nodes grouped with found_on page sources, by email."""
        with self._lock, Session(self._engine) as session:
            emails = [
                str(row[0])
                for row in session.execute(
                    select(Node.label).where(Node.kind == "email").order_by(Node.label)
                ).all()
            ]
            page_by_id = {
                int(pid): str(label)
                for pid, label in session.execute(
                    select(Node.id, Node.label).where(Node.kind == "page")
                ).all()
            }
            email_by_id = {
                int(row[0]): str(row[1])
                for row in session.execute(
                    select(Node.id, Node.label).where(Node.kind == "email")
                ).all()
            }
            edge_rows = session.execute(
                select(Edge.dst, Edge.src).where(Edge.rel == "found_on")
            ).all()
        sources = _group_sources(emails, page_by_id, email_by_id, edge_rows)
        return [{"email": email, "found_on": sources[email]} for email in emails]

    def people_for_domain(self, domain: str) -> list[dict[str, Any]]:
        """People linked (any rel, either direction) to the domain/company nodes."""
        did = self.node_id("domain", domain)
        people: dict[int, dict[str, Any]] = {}
        starts = [x for x in (did, self.node_id("company", domain)) if x is not None]
        for start in starts:
            for nb in self.neighbors(start, direction="both"):
                if nb["kind"] == "person":
                    people[nb["id"]] = nb
        return list(people.values())

    def checkpoint(self) -> None:
        for attempt in range(3):
            try:
                with self._lock, self._engine.begin() as conn:
                    conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
            except Exception:
                time.sleep(0.1 * (attempt + 1))
            else:
                return

    def stats(self) -> dict[str, Any]:
        with self._lock, Session(self._engine) as session:
            nodes = session.execute(
                select(Node.kind, func.count()).group_by(Node.kind)
            ).all()
            edges = int(
                session.execute(select(func.count()).select_from(Edge)).scalar_one()
            )
        return {"nodes_by_kind": dict(nodes), "edges": edges}

    @contextmanager
    def locked_connection(self) -> Generator[sqlite3.Connection, None, None]:
        # Compatibility seam for scheduler reorg raw SQL until contract (19).
        with self._lock:
            raw = self._engine.raw_connection()
            try:
                yield cast(sqlite3.Connection, raw)
                raw.commit()
            finally:
                raw.close()

    def close(self) -> None:
        with self._lock:
            self._engine.dispose()
