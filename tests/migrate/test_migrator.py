"""Migrator: v1 production-shaped fixture, counts, rollback, canary, soak."""

import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from walkcroc.bootstrap import run_cycle
from walkcroc.cli.client import Client
from walkcroc.daemon import api, lifecycle
from walkcroc.daemon.migrator import restore_snapshot, run_migrations
from walkcroc.daemon.serve import serve
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB


def _version(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
        return int(row[0]) if row and str(row[0]) == "0001" else 0
    except Exception:
        return 0
    finally:
        conn.close()


def _counts(db_path: Path, tables: tuple[str, ...]) -> dict[str, int]:
    queries = {
        "domains": "SELECT COUNT(*) FROM domains",
        "visited": "SELECT COUNT(*) FROM visited",
        "queued_urls": "SELECT COUNT(*) FROM queued_urls",
        "nodes": "SELECT COUNT(*) FROM nodes",
        "edges": "SELECT COUNT(*) FROM edges",
    }
    conn = sqlite3.connect(db_path)
    try:
        return {
            table: int(conn.execute(queries[table]).fetchone()[0]) for table in tables
        }
    finally:
        conn.close()


FRONTIER_DDL = """
CREATE TABLE domains (
    domain TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'pending',
    pages INTEGER NOT NULL DEFAULT 0,
    emails_found INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0
);
CREATE TABLE visited (
    url_hash TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    domain TEXT NOT NULL,
    status INTEGER,
    fetched_at REAL NOT NULL
);
CREATE TABLE queued_urls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL,
    url_hash TEXT NOT NULL,
    url TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 0,
    depth INTEGER NOT NULL DEFAULT 0,
    UNIQUE(domain, url_hash)
);
CREATE INDEX idx_queue_domain_pri ON queued_urls(domain, priority DESC, id);
"""
GRAPH_DDL = """
CREATE TABLE nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    props TEXT NOT NULL DEFAULT '{}',
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    UNIQUE(kind, label)
);
CREATE TABLE edges (
    src INTEGER NOT NULL,
    dst INTEGER NOT NULL,
    rel TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    ts REAL NOT NULL,
    UNIQUE(src, dst, rel)
);
CREATE INDEX idx_edges_src ON edges(src, rel);
CREATE INDEX idx_edges_dst ON edges(dst, rel);
CREATE INDEX idx_nodes_kind ON nodes(kind);
"""

PROD_TSV = Path("/root/projects/internship/leads/vm-emails-all.tsv")


def _v1_fixture(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    fconn = sqlite3.connect(out / "frontier.db")
    fconn.executescript(FRONTIER_DDL)
    fconn.execute("INSERT INTO domains VALUES ('fixture.dev', 'bogus', 3, 2, 100.0)")
    fconn.execute("INSERT INTO domains VALUES ('example.dev', 'done', 5, 0, 100.0)")
    fconn.execute(
        "INSERT INTO visited VALUES "
        "('h1', 'https://fixture.dev/', 'fixture.dev', 200, 100.0)"
    )
    fconn.execute(
        "INSERT INTO queued_urls(domain, url_hash, url, priority, depth) "
        "VALUES ('fixture.dev', 'h2', 'https://fixture.dev/about', 70, 1)"
    )
    fconn.commit()
    fconn.close()
    gconn = sqlite3.connect(out / "graph.db")
    gconn.executescript(GRAPH_DDL)
    gconn.execute(
        "INSERT INTO nodes VALUES (1, 'page', 'https://fixture.dev/', '{}', 0, 0)"
    )
    gconn.execute(
        "INSERT INTO nodes VALUES (2, 'email', 'alice@fixture.dev', 'not-json', 0, 0)"
    )
    gconn.execute(
        "INSERT INTO edges VALUES (1, 2, 'found_on', 'https://fixture.dev/', 0)"
    )
    gconn.commit()
    gconn.close()
    (out / "browser_queue.jsonl").write_text(
        json.dumps(
            {
                "domain": "fixture.dev",
                "url": "https://fixture.dev/js",
                "reason": "js_empty_or_thin",
            }
        )
        + "\n",
        encoding="utf-8",
    )


def test_migrate_counts_repair_snapshot_and_idempotent(tmp_path: Path) -> None:
    out = tmp_path / "data"
    _v1_fixture(out)
    report = run_migrations(out)
    assert report["migrated"] is True
    assert report["before"] == {
        "frontier": {"domains": 2, "visited": 1, "queued_urls": 1},
        "graph": {"nodes": 2, "edges": 1},
    }
    assert report["after"] == report["before"]
    assert report["snapshot"]
    assert Path(str(report["snapshot"])).exists()
    frontier = Frontier(out / "frontier.db")
    assert frontier.domain_status("fixture.dev") == "pending"
    assert frontier.queue_len("fixture.dev") == 1
    frontier.close()
    graph = GraphDB(out / "graph.db")
    node_id = graph.node_id("email", "alice@fixture.dev")
    assert node_id is not None
    node = graph.node(node_id)
    assert node is not None
    assert node["props"] == {}
    graph.close()
    again = run_migrations(out)
    assert again["migrated"] is False
    assert again["snapshot"] is None
    assert again["after"] == again["before"]


def test_restore_snapshot_rolls_back(tmp_path: Path) -> None:
    out = tmp_path / "data"
    _v1_fixture(out)
    report = run_migrations(out)
    snapshot_dir = Path(str(report["snapshot"]))
    restore_snapshot(snapshot_dir, out)
    assert _version(out / "graph.db") == 0
    assert _counts(out / "graph.db", ("nodes", "edges")) == {
        "nodes": 2,
        "edges": 1,
    }


@pytest.mark.skipif(not PROD_TSV.exists(), reason="production TSV copy not present")
def test_migrate_production_copy_counts_match(tmp_path: Path) -> None:
    out = tmp_path / "data"
    _v1_fixture(out)
    rows = [
        line.split("\t")
        for line in PROD_TSV.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    ts = 1700000000.0
    gconn = sqlite3.connect(out / "graph.db")
    for email, _kind, source in rows:
        if "@" not in email:
            continue
        gconn.execute(
            "INSERT OR IGNORE INTO nodes(kind, label, props, first_seen, last_seen) "
            "VALUES ('page', ?, '{}', ?, ?)",
            (source, ts, ts),
        )
        gconn.execute(
            "INSERT OR IGNORE INTO nodes(kind, label, props, first_seen, last_seen) "
            "VALUES ('email', ?, '{}', ?, ?)",
            (email, ts, ts),
        )
        gconn.execute(
            "INSERT OR IGNORE INTO edges(src, dst, rel, source, ts) "
            "SELECT p.id, e.id, 'found_on', ?, ? FROM nodes p, nodes e "
            "WHERE p.kind='page' AND p.label=? AND e.kind='email' AND e.label=?",
            (source, ts, source, email),
        )
    gconn.commit()
    before = _counts(out / "graph.db", ("nodes", "edges"))
    gconn.close()
    report = run_migrations(out)
    assert report["after"]["graph"] == before
    assert before["nodes"] >= 2000, before


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        pages = {
            "/": '<html><body>alice@fixture.dev <a href="/about">a</a></body></html>',
            "/about": "<html><body>bob@fixture.dev</body></html>",
        }
        body = pages.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args: object) -> None:
        pass


def test_canary_cycle_and_daemon_soak_on_migrated_copy(tmp_path: Path) -> None:
    out = tmp_path / "data"
    _v1_fixture(out)
    run_migrations(out)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dom = f"127.0.0.1:{srv.server_address[1]}"
    try:
        frontier = Frontier(out / "frontier.db")
        frontier.register_domains([dom])
        frontier.close()
        cfg = CrawlConfig(
            out_dir=out, http_lane=True, browser_lane=False, delay_seconds=0
        )
        stats = run_cycle(out, {dom}, cfg, names=["http"])
        assert stats["pages"] >= 2, stats
        graph = GraphDB(out / "graph.db")
        found = {e["email"] for e in graph.emails_for_domain("fixture.dev")}
        graph.close()
        assert {"alice@fixture.dev", "bob@fixture.dev"} <= found, found
        # soak: daemon API client against the migrated data dir
        state = tmp_path / "state"
        token = lifecycle.issue_token(state)
        stop = threading.Event()
        httpd = api.create_server(out, state, "127.0.0.1", 0, token, stop)
        port = int(httpd.server_address[1])
        lifecycle.write_service_info(
            state,
            {
                "pid": os.getpid(),
                "host": "127.0.0.1",
                "port": port,
                "out_dir": str(out),
            },
        )
        thread = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        try:
            client = Client(state)
            assert client.running()
            assert "frontier" in client.stats()
            assert client.tree(dom)["domain"] == dom
            assert "frontier" in client.watch()
            assert client.stop()["stopping"] is True
            assert stop.is_set()
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=10)
    finally:
        srv.shutdown()


def test_damaged_db_refuses_daemon_startup(tmp_path: Path) -> None:
    out = tmp_path / "data"
    out.mkdir(parents=True)
    (out / "graph.db").write_bytes(b"this is not a sqlite database")
    state = tmp_path / "state"
    assert serve(out_dir=out, state_dir=state, port=0) == 2
    events = [
        json.loads(line)
        for line in (state / "logs" / "walkcroc.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert len(events) == 1
    assert events[0]["event"] == "daemon.start_failed"
    assert events[0]["reason"] == "migration_failed"
