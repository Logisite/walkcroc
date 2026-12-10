"""Graph store: people / companies / domains / repos / accounts / emails.

SQLite-backed node+edge graph (WAL, thread-safe via a lock). Nodes are
keyed by (type, normalised label) so the same person discovered via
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
from pathlib import Path


def _norm_label(kind: str, label: str) -> str:
    lab = label.strip()
    if kind in ("email", "domain"):
        lab = lab.lower()
    if kind == "domain":
        lab = lab.removeprefix("www.").rstrip("/")
    if kind == "account":
        lab = lab.lstrip("@").lower()
    return lab


class GraphDB:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                label TEXT NOT NULL,
                props TEXT NOT NULL DEFAULT '{}',
                first_seen REAL NOT NULL,
                last_seen REAL NOT NULL,
                UNIQUE(kind, label)
            );
            CREATE TABLE IF NOT EXISTS edges (
                src INTEGER NOT NULL,
                dst INTEGER NOT NULL,
                rel TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                ts REAL NOT NULL,
                UNIQUE(src, dst, rel)
            );
            CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src, rel);
            CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst, rel);
            CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind);
            """
        )
        self._conn.commit()

    # -- nodes ------------------------------------------------------------
    def upsert_node(self, kind: str, label: str, props: dict | None = None) -> int:
        lab = _norm_label(kind, label)
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT id, props FROM nodes WHERE kind=? AND label=?", (kind, lab)
            ).fetchone()
            if row is None:
                cur = self._conn.execute(
                    "INSERT INTO nodes(kind, label, props, first_seen, last_seen) VALUES (?,?,?,?,?)",
                    (kind, lab, json.dumps(props or {}), now, now),
                )
                self._conn.commit()
                return int(cur.lastrowid)
            node_id, old_props = row
            merged = {**json.loads(old_props or "{}"), **(props or {})}
            self._conn.execute(
                "UPDATE nodes SET props=?, last_seen=? WHERE id=?",
                (json.dumps(merged), now, node_id),
            )
            self._conn.commit()
            return int(node_id)

    def node_id(self, kind: str, label: str) -> int | None:
        lab = _norm_label(kind, label)
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM nodes WHERE kind=? AND label=?", (kind, lab)
            ).fetchone()
        return int(row[0]) if row else None

    def node(self, node_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, kind, label, props FROM nodes WHERE id=?", (node_id,)
            ).fetchone()
        if not row:
            return None
        return {"id": row[0], "kind": row[1], "label": row[2], "props": json.loads(row[3] or "{}")}

    # -- edges ------------------------------------------------------------
    def add_edge(self, src_kind: str, src_label: str, rel: str,
                 dst_kind: str, dst_label: str, source: str = "") -> tuple[int, int]:
        s = self.upsert_node(src_kind, src_label)
        d = self.upsert_node(dst_kind, dst_label)
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO edges(src, dst, rel, source, ts) VALUES (?,?,?,?,?)",
                (s, d, rel, source, time.time()),
            )
            self._conn.commit()
        return s, d

    def neighbors(self, node_id: int, rel: str | None = None, direction: str = "out") -> list[dict]:
        """Neighbour nodes via outgoing (out), incoming (in), or both edges."""
        q = (
            "SELECT n.id, n.kind, n.label, n.props, e.rel FROM edges e "
            "JOIN nodes n ON n.id = e.dst WHERE e.src = ?"
        )
        params: list = [node_id]
        if rel:
            q += " AND e.rel = ?"; params.append(rel)
        rows = []
        with self._lock:
            if direction in ("out", "both"):
                rows += self._conn.execute(q, params).fetchall()
            if direction in ("in", "both"):
                q2 = q.replace("e.src = ?", "e.dst = ?").replace("n.id = e.dst", "n.id = e.src")
                rows += self._conn.execute(q2, params).fetchall()
        return [{"id": r[0], "kind": r[1], "label": r[2], "props": json.loads(r[3] or "{}"), "rel": r[4]} for r in rows]

    # -- convenience queries ------------------------------------------------
    def emails_for_domain(self, domain: str) -> list[dict]:
        """Email nodes whose domain part matches (exact or subdomain)."""
        dom = _norm_label("domain", domain)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, label, props FROM nodes WHERE kind='email'"
            ).fetchall()
        out = []
        for nid, label, props in rows:
            host = label.partition("@")[2]
            if host == dom or host.endswith("." + dom):
                out.append({"id": nid, "email": label, "props": json.loads(props or "{}")})
        return out

    def people_for_domain(self, domain: str) -> list[dict]:
        """People linked (any rel, either direction) to the domain/company nodes."""
        did = self.node_id("domain", domain)
        people = {}
        for start in {did, self.node_id("company", domain)} - {None}:
            for nb in self.neighbors(start, direction="both"):
                if nb["kind"] == "person":
                    people[nb["id"]] = nb
        return list(people.values())

    def stats(self) -> dict:
        with self._lock:
            nodes = self._conn.execute("SELECT kind, COUNT(*) FROM nodes GROUP BY kind").fetchall()
            edges = self._conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        return {"nodes_by_kind": dict(nodes), "edges": edges}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
