"""Neighborhood query: kernel resolution, kind distribution, API, CLI."""

import json
import os
import threading
from pathlib import Path

import pytest

from walkcroc.bootstrap import build_context
from walkcroc.cli import main
from walkcroc.cli.client import Client
from walkcroc.daemon import app, lifecycle
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph.models import Node


def _seeded(tmp_path: Path) -> GraphDB:
    graph = GraphDB(tmp_path / "graph.db")
    graph.add_edge(
        "page", "https://example.dev/about", "found_on", "email", "alice@example.dev"
    )
    graph.add_edge("person", "Alice", "has_email", "email", "alice@example.dev")
    graph.add_edge("account", "hn:alice", "has_email", "email", "bob@example.dev")
    graph.upsert_node("email", "carol@example.dev", {"kind": "personal"})
    graph.upsert_node("domain", "example.dev")
    graph.add_edge("domain", "example.dev", "employs", "person", "Alice")
    return graph


def _insert_legacy(graph: GraphDB, label: str) -> None:
    with graph.transaction() as session:
        session.add(
            Node(kind="email", label=label, props="{}", first_seen=1.0, last_seen=1.0)
        )


def test_neighborhood_resolves_email_and_groups_edges(tmp_path: Path) -> None:
    graph = _seeded(tmp_path)
    found = graph.neighborhood("alice@example.dev")
    assert found is not None
    assert found["kind"] == "email"
    inbound_rels = {n["rel"] for n in found["inbound"]}
    assert inbound_rels == {"found_on", "has_email"}
    account = graph.neighborhood("bob@example.dev")
    assert account is not None
    assert account["inbound"][0]["label"] == "hn:alice"
    assert graph.neighborhood("nobody@example.dev") is None
    by_kind = graph.neighborhood("example.dev", kind="domain")
    assert by_kind is not None
    assert by_kind["kind"] == "domain"
    dist = graph.kind_distribution()
    assert dist.get("unclassified", 0) == 0
    assert dist.get("third_party", 0) == 2
    assert dist.get("personal", 0) == 1
    stats = graph.stats()
    assert stats["email_kinds"].get("unclassified", 0) == 0
    _insert_legacy(graph, "dave@example.dev")
    assert graph.kind_distribution().get("unclassified", 0) == 1
    changed = graph.backfill_email_kinds({"example.dev"})
    assert changed >= 1
    after = graph.kind_distribution()
    assert after.get("unclassified", 0) == 0
    assert after.get("personal", 0) == 4
    graph.close()


def test_neighbors_api_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    state = tmp_path / "state"
    out.mkdir(parents=True)
    graph = _seeded(out)
    graph.close()
    token = lifecycle.issue_token(state)
    httpd = app.create_server(out, state, "127.0.0.1", 0, token, threading.Event())
    port = int(httpd.server_address[1])
    lifecycle.write_service_info(
        state,
        {"pid": os.getpid(), "host": "127.0.0.1", "port": port, "out_dir": str(out)},
    )
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        client = Client(state)
        found = client.neighbors("alice@example.dev")
        assert found["label"] == "alice@example.dev"
        assert {n["rel"] for n in found["inbound"]} == {"found_on", "has_email"}
        anonymous = client.get("/api/emails?domain=example.dev&limit=5")
        assert anonymous["total"] >= 3
        assert main(["--state-dir", str(state), "neighbors", "alice@example.dev"]) == 0
        printed = json.loads(capsys.readouterr().out)
        assert printed["label"] == "alice@example.dev"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=10)
    ctx = build_context(out, set())
    ctx.close()
    _ = CrawlConfig
