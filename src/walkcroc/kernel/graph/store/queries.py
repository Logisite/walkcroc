"""Read-side graph queries: nodes, edges, neighbourhoods, exports."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from walkcroc.kernel.graph.models import Edge, Node
from walkcroc.kernel.graph.store.base import StoreBase, norm_label

log = logging.getLogger(__name__)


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


class Queries(StoreBase):
    def node_id(self, kind: str, label: str) -> int | None:
        lab = norm_label(kind, label)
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

    def domain_labels(self, limit: int = 200, offset: int = 0) -> list[str]:
        """Bounded page of domain labels (ordered) for background workers."""
        with self._lock, Session(self._engine) as session:
            rows = session.execute(
                select(Node.label)
                .where(Node.kind == "domain")
                .order_by(Node.label)
                .limit(limit)
                .offset(offset)
            ).all()
        return [str(r[0]) for r in rows]

    def emails_for_domain(self, domain: str) -> list[dict[str, Any]]:
        """Email nodes whose domain part matches (exact or subdomain)."""
        dom = norm_label("domain", domain)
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
        try:
            return self._duck().export_emails()
        except Exception:
            log.debug(
                "duckdb read unavailable; falling back to sqlalchemy",
                exc_info=True,
            )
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

    def neighborhood(
        self, label: str, kind: str | None = None
    ) -> dict[str, Any] | None:
        resolved = self._resolve(label, kind)
        if resolved is None:
            return None
        node_id, node_kind, node_label, props = resolved
        inbound = self.neighbors(node_id, direction="in")
        outbound = self.neighbors(node_id, direction="out")
        return {
            "id": node_id,
            "kind": node_kind,
            "label": node_label,
            "props": props,
            "inbound": inbound,
            "outbound": outbound,
        }

    def resolve(
        self, label: str, kind: str | None = None
    ) -> tuple[int, str, str, dict[str, Any]] | None:
        """Resolve a label (optionally kind-filtered) to a stored node."""
        return self._resolve(label, kind)

    def _resolve(
        self, label: str, kind: str | None
    ) -> tuple[int, str, str, dict[str, Any]] | None:
        with self._lock, Session(self._engine) as session:
            if kind is not None:
                node_id = self.node_id(kind, label)
                if node_id is None:
                    return None
                row = session.execute(
                    select(Node.id, Node.kind, Node.label, Node.props).where(
                        Node.id == node_id
                    )
                ).fetchone()
            else:
                row = session.execute(
                    select(Node.id, Node.kind, Node.label, Node.props).where(
                        Node.label == norm_label("email", label)
                        if "@" in label
                        else Node.label == label.strip()
                    )
                ).fetchone()
        if not row:
            return None
        return int(row[0]), str(row[1]), str(row[2]), json.loads(row[3] or "{}")

    def snapshot(self) -> dict[str, Any]:
        """Full node/edge snapshot for read-side analysis (NetworkX)."""
        try:
            return self._duck().snapshot()
        except Exception:
            log.debug(
                "duckdb read unavailable; falling back to sqlalchemy",
                exc_info=True,
            )
        with self._lock, Session(self._engine) as session:
            nodes = [
                {
                    "id": int(r[0]),
                    "kind": str(r[1]),
                    "label": str(r[2]),
                    "props": json.loads(r[3] or "{}"),
                }
                for r in session.execute(
                    select(Node.id, Node.kind, Node.label, Node.props)
                ).all()
            ]
            edges = [
                {
                    "src": int(r[0]),
                    "dst": int(r[1]),
                    "rel": str(r[2]),
                    "source": str(r[3] or ""),
                }
                for r in session.execute(
                    select(Edge.src, Edge.dst, Edge.rel, Edge.source)
                ).all()
            ]
        return {"nodes": nodes, "edges": edges}

    def multi_hop_neighbors(
        self,
        label: str,
        kind: str | None = None,
        hops: int = 2,
        limit: int = 200,
    ) -> dict[str, Any] | None:
        """Undirected neighbourhood within N hops (DuckDB, BFS fallback)."""
        resolved = self._resolve(label, kind)
        if resolved is None:
            return None
        seed_id, node_kind, node_label, props = resolved
        depth = max(1, min(int(hops), 4))
        rows: list[dict[str, Any]] | None = None
        try:
            rows = self._duck().neighborhood_hops(seed_id, depth, int(limit))
        except Exception:
            rows = None
        if rows is None:
            rows = self._bfs_neighbors(seed_id, depth, int(limit))
        return {
            "id": seed_id,
            "kind": node_kind,
            "label": node_label,
            "props": props,
            "hops": depth,
            "neighbors": rows,
        }

    def _bfs_neighbors(
        self, seed_id: int, depth: int, limit: int
    ) -> list[dict[str, Any]]:
        seen: dict[int, dict[str, Any]] = {}
        frontier = {seed_id}
        for level in range(1, depth + 1):
            nxt: set[int] = set()
            for nid in frontier:
                for nb in self.neighbors(nid, direction="both"):
                    other = int(nb["id"])
                    if other == seed_id:
                        continue
                    if other not in seen:
                        seen[other] = {**nb, "depth": level}
                    nxt.add(other)
            frontier = nxt
            if len(seen) >= limit:
                break
        return list(seen.values())[:limit]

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
