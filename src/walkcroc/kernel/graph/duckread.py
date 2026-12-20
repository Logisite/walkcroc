"""DuckDB read layer over the SQLite graph tables (reads only).

The daemon keeps writing through SQLAlchemy/SQLite. Analytical and
multi-hop reads attach the same database read-only through DuckDB,
so neighbourhood walks and aggregations run as single queries
instead of hand-stitched joins. Callers fall back to the SQLAlchemy
paths when DuckDB is unavailable on a machine.

One DuckDB connection is cached per reader: connection setup (and
the sqlite extension load) costs more than the queries themselves
at this graph size, so per-call connections would hide the win.
Queries are serialised under a lock; DuckDB connections are not
safe for concurrent use.
"""

from __future__ import annotations

import json
import threading
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

import duckdb


class DuckReader:
    def __init__(self, db_path: Path) -> None:
        self._db_path = Path(db_path)
        self._lock = threading.Lock()
        self._con: duckdb.DuckDBPyConnection | None = None

    def _connection(self) -> duckdb.DuckDBPyConnection:
        if self._con is None:
            con = duckdb.connect()
            con.execute("ATTACH ? AS g (TYPE SQLITE, READ_ONLY)", [str(self._db_path)])
            self._con = con
        return self._con

    def _fetchall(self, sql: str, params: list[Any] | None = None) -> list[Any]:
        with self._lock:
            rows = self._connection().execute(sql, params or []).fetchall()
        return cast(list[Any], rows)

    def close(self) -> None:
        with self._lock:
            if self._con is not None:
                self._con.close()
                self._con = None

    def snapshot(self) -> dict[str, Any]:
        """All nodes/edges as plain dicts (DuckDB tuple fetch, fast path)."""
        node_rows = self._fetchall("SELECT id, kind, label, props FROM g.nodes")
        edge_rows = self._fetchall("SELECT src, dst, rel, source FROM g.edges")
        nodes: list[dict[str, Any]] = []
        for nid, kind, label, props in cast(list[tuple[Any, ...]], node_rows):
            parsed: dict[str, Any] = {}
            if isinstance(props, str) and props:
                with suppress(Exception):
                    loaded: object = json.loads(props)
                    if isinstance(loaded, dict):
                        parsed = cast(dict[str, Any], loaded)
            nodes.append(
                {
                    "id": int(nid),
                    "kind": str(kind),
                    "label": str(label),
                    "props": parsed,
                }
            )
        edges = [
            {
                "src": int(src),
                "dst": int(dst),
                "rel": str(rel),
                "source": str(source or ""),
            }
            for src, dst, rel, source in cast(list[tuple[Any, ...]], edge_rows)
        ]
        return {"nodes": nodes, "edges": edges}

    def kind_distribution(self) -> dict[str, int]:
        rows = self._fetchall(
            """
            SELECT coalesce(
                nullif(json_extract_string(props, '$.kind'), ''), 'unclassified'
            ) AS bucket,
                   count(*) AS n
            FROM g.nodes
            WHERE kind = 'email'
            GROUP BY bucket
            """
        )
        result: dict[str, int] = {}
        for bucket, n in cast(list[tuple[Any, Any]], rows):
            result[str(bucket)] = int(n)
        return result

    def neighborhood_hops(
        self, seed_id: int, hops: int, limit: int
    ) -> list[dict[str, Any]]:
        depth = max(1, min(int(hops), 4))
        rows = self._fetchall(
            """
            WITH RECURSIVE e2(src, dst, rel, dir) AS (
                SELECT src, dst, rel, 'out' FROM g.edges
                UNION ALL
                SELECT dst, src, rel, 'in' FROM g.edges
            ), walk(id, rel, dir, depth) AS (
                SELECT dst, rel, dir, 1 FROM e2 WHERE src = ?
                UNION ALL
                SELECT e.dst, e.rel, e.dir, w.depth + 1
                FROM walk w JOIN e2 e ON e.src = w.id
                WHERE w.depth < ?
            )
            SELECT DISTINCT n.id, n.kind, n.label, n.props,
                   w.rel, w.depth, w.dir
            FROM walk w JOIN g.nodes n ON n.id = w.id
            WHERE w.id <> ?
            ORDER BY w.depth, n.kind, n.label
            LIMIT ?
            """,
            [seed_id, depth, seed_id, int(limit)],
        )
        out: list[dict[str, Any]] = []
        for nid, kind, label, props, rel, dep, direction in cast(
            list[tuple[Any, ...]], rows
        ):
            parsed: dict[str, Any] = {}
            if isinstance(props, str) and props:
                with suppress(Exception):
                    loaded: object = json.loads(props)
                    if isinstance(loaded, dict):
                        parsed = cast(dict[str, Any], loaded)
            out.append(
                {
                    "id": int(nid),
                    "kind": str(kind),
                    "label": str(label),
                    "props": parsed,
                    "rel": str(rel),
                    "depth": int(dep),
                    "dir": str(direction),
                }
            )
        return out

    def export_emails(self) -> list[dict[str, Any]]:
        rows = self._fetchall(
            """
            SELECT n.label AS email, list(p.label)
            FROM g.nodes n
            LEFT JOIN g.edges e ON e.dst = n.id AND e.rel = 'found_on'
            LEFT JOIN g.nodes p ON p.id = e.src
            WHERE n.kind = 'email'
            GROUP BY n.label
            ORDER BY n.label
            """
        )
        out: list[dict[str, Any]] = []
        for email, pages in cast(list[tuple[Any, Any]], rows):
            found: list[str] = []
            if isinstance(pages, list):
                found = sorted({str(x) for x in cast(list[Any], pages) if x})
            out.append({"email": str(email), "found_on": found})
        return out
