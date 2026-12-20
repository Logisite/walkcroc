#!/usr/bin/env python3
"""Benchmark graph reads/algorithms on a production-sized synthetic copy.

Generates a graph via the SQLAlchemy models (bulk insert), then times:
kind distribution (DuckDB vs SQLAlchemy scan), provenance export
(DuckDB vs SQLAlchemy joins), multi-hop neighbourhood (DuckDB
recursive CTE vs Python BFS fallback), and NetworkX load plus
personalized PageRank / Louvain / shortest path timings.

Usage: uv run python scripts/bench_graph.py [domains]
"""

from __future__ import annotations

import contextlib
import json
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph import analysis as ga
from walkcroc.kernel.graph.duckread import DuckReader
from walkcroc.kernel.graph.models import Edge, Node


def _seed(db_path: Path, domains: int) -> GraphDB:
    graph = GraphDB(db_path)
    now = time.time()
    with graph.transaction() as session:
        nodes: list[Node] = []
        edges: list[Edge] = []

        def node(kind: str, label: str, props: str = "{}") -> Node:
            row = Node(
                kind=kind, label=label, props=props, first_seen=now, last_seen=now
            )
            session.add(row)
            session.flush()
            nodes.append(row)
            return row

        for idx in range(domains):
            dom = f"d{idx}.dev"
            domain = node("domain", dom)
            page = node("page", f"https://{dom}/about")
            for suffix in ("a", "b"):
                name = f"person{idx}{suffix}"
                person = node("person", name)
                email = node(
                    "email",
                    f"{name}@{dom}",
                    json.dumps({"kind": "personal"}),
                )
                account = node("account", f"hn:user{idx}{suffix}")
                edges.append(
                    Edge(src=domain.id, dst=person.id, rel="employs", source="", ts=now)
                )
                edges.append(
                    Edge(
                        src=person.id, dst=email.id, rel="has_email", source="", ts=now
                    )
                )
                edges.append(
                    Edge(src=page.id, dst=email.id, rel="found_on", source="", ts=now)
                )
                edges.append(
                    Edge(
                        src=account.id,
                        dst=email.id,
                        rel="has_email",
                        source="",
                        ts=now,
                    )
                )
            if idx % 10 == 0:
                session.add_all(edges)
                edges.clear()
        session.add_all(edges)
    return graph


def _sqlalchemy_kind_distribution(graph: GraphDB) -> dict[str, int]:
    dist: dict[str, int] = {}
    # Replicates the pre-DuckDB scan: pull every props blob, parse in Python.
    engine = graph._engine  # noqa: SLF001  (benchmark reaches the store engine)
    with Session(engine) as session:
        rows = session.execute(select(Node.props).where(Node.kind == "email")).all()
    for (props_json,) in rows:
        bucket = "unclassified"
        with contextlib.suppress(Exception):
            parsed: object = json.loads(props_json or "{}")
            if isinstance(parsed, dict):
                raw = parsed.get("kind")
                if isinstance(raw, str) and raw:
                    bucket = raw
        dist[bucket] = dist.get(bucket, 0) + 1
    return dist


def _sqlalchemy_export(graph: GraphDB) -> list[dict[str, Any]]:
    engine = graph._engine  # noqa: SLF001
    with Session(engine) as session:
        page_by_id = {
            int(pid): str(label)
            for pid, label in session.execute(
                select(Node.id, Node.label).where(Node.kind == "page")
            ).all()
        }
        email_by_id = {
            int(eid): str(label)
            for eid, label in session.execute(
                select(Node.id, Node.label).where(Node.kind == "email")
            ).all()
        }
        edge_rows = session.execute(
            select(Edge.dst, Edge.src).where(Edge.rel == "found_on")
        ).all()
    sources: dict[str, list[str]] = {e: [] for e in email_by_id.values()}
    for dst, src in edge_rows:
        email = email_by_id.get(int(dst))
        page_url = page_by_id.get(int(src))
        if email and page_url and page_url not in sources[email]:
            sources[email].append(page_url)
    return [{"email": e, "found_on": sorted(sources[e])} for e in sorted(sources)]


def _emit(line: str) -> None:
    sys.stdout.write(line + "\n")


def _time(label: str, fn: Callable[[], Any], repeats: int = 5) -> float:
    samples: list[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    median = statistics.median(samples)
    _emit(f"| {label} | {median:.2f} ms |")
    return median


def main() -> int:
    domains = int(sys.argv[1]) if len(sys.argv) > 1 else 4000
    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "graph.db"
        graph = _seed(db_path, domains)
        snap = graph.snapshot()
        _emit(
            f"synthetic graph: {len(snap['nodes'])} nodes, {len(snap['edges'])} edges"
        )
        _emit("")
        _emit("| Query | Median latency |")
        _emit("|---|---|")
        duck = DuckReader(db_path)
        _time("kind distribution (DuckDB)", duck.kind_distribution)
        _time(
            "kind distribution (SQLAlchemy scan)",
            lambda: _sqlalchemy_kind_distribution(graph),
        )
        _time("provenance export (DuckDB)", duck.export_emails)
        _time(
            "provenance export (SQLAlchemy)",
            lambda: _sqlalchemy_export(graph),
            repeats=3,
        )
        seed = graph.resolve("d0.dev", "domain")
        if seed is None:
            msg = "seed domain missing from synthetic graph"
            raise SystemExit(msg)
        seed_id = seed[0]
        _time(
            "2-hop neighbourhood (DuckDB recursive)",
            lambda: duck.neighborhood_hops(seed_id, 2, 200),
        )
        _time(
            "2-hop neighbourhood (Python BFS)",
            lambda: graph._bfs_neighbors(seed_id, 2, 200),  # noqa: SLF001
        )
        _time(
            "3-hop neighbourhood (DuckDB recursive)",
            lambda: duck.neighborhood_hops(seed_id, 3, 200),
        )
        _time("NetworkX graph load", lambda: ga.build_graph(graph), repeats=3)
        _time(
            "personalized PageRank",
            lambda: ga.personalized_pagerank(graph, "d0.dev", kind="domain", top=10),
            repeats=3,
        )
        _time("Louvain communities", lambda: ga.communities(graph), repeats=3)
        _time(
            "shortest path domain->email",
            lambda: ga.shortest_path(
                graph,
                "d0.dev",
                "person0a@d0.dev",
                from_kind="domain",
                to_kind="email",
            ),
            repeats=3,
        )
        graph.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
