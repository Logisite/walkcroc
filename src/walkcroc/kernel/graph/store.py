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
import logging
import threading
import time
from collections.abc import Generator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import create_engine, func, insert, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from walkcroc.kernel.graph.kinds import classify_email
from walkcroc.kernel.graph.models import Edge, GraphBase, Node

if TYPE_CHECKING:
    from walkcroc.kernel.graph.duckread import DuckReader

log = logging.getLogger(__name__)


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
        self._db_path = Path(db_path)
        self._duck_reader: DuckReader | None = None
        self._lock = threading.RLock()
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
    @staticmethod
    def _with_email_kind(
        kind: str, label: str, props: dict[str, Any]
    ) -> dict[str, Any]:
        if kind == "email" and not props.get("kind"):
            props = {**props, "kind": classify_email(label, set())}
        return props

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
                    props=json.dumps(
                        self._with_email_kind(kind, lab, dict(props or {}))
                    ),
                    first_seen=now,
                    last_seen=now,
                )
                session.add(node)
                session.flush()
                node_id = int(node.id)
            else:
                merged: dict[str, Any] = self._with_email_kind(
                    kind,
                    lab,
                    {
                        **json.loads(node.props or "{}"),
                        **(props or {}),
                    },
                )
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
        src_props: dict[str, Any] | None = None,
        dst_props: dict[str, Any] | None = None,
    ) -> tuple[int, int]:
        s = self.upsert_node(src_kind, src_label, src_props)
        d = self.upsert_node(dst_kind, dst_label, dst_props)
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
                        Node.label == _norm_label("email", label)
                        if "@" in label
                        else Node.label == label.strip()
                    )
                ).fetchone()
        if not row:
            return None
        return int(row[0]), str(row[1]), str(row[2]), json.loads(row[3] or "{}")

    def kind_distribution(self) -> dict[str, int]:
        try:
            return self._duck().kind_distribution()
        except Exception:
            log.debug(
                "duckdb read unavailable; falling back to sqlalchemy",
                exc_info=True,
            )
        with self._lock, Session(self._engine) as session:
            rows = session.execute(select(Node.props).where(Node.kind == "email")).all()
        dist: dict[str, int] = {}
        for (props_json,) in rows:
            bucket = "unclassified"
            parsed: object = None
            with suppress(Exception):
                parsed = json.loads(props_json or "{}")
            if isinstance(parsed, dict):
                raw = cast(dict[str, Any], parsed).get("kind")
                if isinstance(raw, str) and raw:
                    bucket = raw
            dist[bucket] = dist.get(bucket, 0) + 1
        return dist

    def backfill_email_kinds(self, seed_domains: set[str]) -> int:
        """Stamp/refresh kind on every email node; returns changed count.

        Non-destructive complement to the reorg sweep: rows are never
        deleted here, only reclassified against the given seed set.
        """
        seeds = {s.lower().removeprefix("www.").rstrip("/") for s in seed_domains}
        changed = 0
        with self._lock, Session(self._engine) as session:
            rows = (
                session.execute(select(Node).where(Node.kind == "email"))
                .scalars()
                .all()
            )
            for node in rows:
                parsed: object = None
                with suppress(Exception):
                    parsed = json.loads(node.props or "{}")
                props: dict[str, Any] = (
                    dict(cast(dict[str, Any], parsed))
                    if isinstance(parsed, dict)
                    else {}
                )
                new_kind = classify_email(str(node.label), seeds)
                if props.get("kind") != new_kind:
                    props["kind"] = new_kind
                    node.props = json.dumps(props)
                    changed += 1
            session.commit()
        return changed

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
        return {
            "nodes_by_kind": dict(nodes),
            "edges": edges,
            "email_kinds": self.kind_distribution(),
        }

    def nodes_since(self, since: float) -> list[tuple[float, str, str]]:
        """Node first-seen timestamps with kind and classified email kind."""
        stmt = (
            select(Node.first_seen, Node.kind, Node.props)
            .where(Node.first_seen >= since)
            .order_by(Node.first_seen)
        )
        with self._lock, Session(self._engine) as session:
            rows = session.execute(stmt).all()
        out: list[tuple[float, str, str]] = []
        for first_seen, kind, props in rows:
            email_kind = ""
            if str(kind) == "email":
                parsed: object = None
                with suppress(Exception):
                    parsed = json.loads(props or "{}")
                if isinstance(parsed, dict):
                    raw = cast(dict[str, Any], parsed).get("kind")
                    email_kind = str(raw) if raw else "unclassified"
            out.append((float(first_seen), str(kind), email_kind))
        return out

    @contextmanager
    def transaction(self) -> Generator[Session, None, None]:
        with self._lock, Session(self._engine) as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise
            else:
                session.commit()

    def _duck(self) -> DuckReader:
        if self._duck_reader is None:
            from walkcroc.kernel.graph.duckread import DuckReader

            self._duck_reader = DuckReader(self._db_path)
        return self._duck_reader

    def close(self) -> None:
        with self._lock:
            if self._duck_reader is not None:
                self._duck_reader.close()
                self._duck_reader = None
            self._engine.dispose()
