"""Graph algorithms + DuckDB multi-hop reads over the store."""

import json
import os
import threading
from pathlib import Path

import pytest

from walkcroc.cli import main
from walkcroc.cli.client import Client
from walkcroc.daemon import api, lifecycle
from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph import analysis as ga


def _seeded(db_path: Path) -> GraphDB:
    graph = GraphDB(db_path)
    for dom, names in (("alpha.dev", ("Alice", "Bob")), ("beta.dev", ("Carol",))):
        graph.add_edge("domain", dom, "employs", "person", names[0])
        for name in names:
            graph.add_edge("domain", dom, "employs", "person", name)
            graph.add_edge(
                "person", name, "has_email", "email", f"{name.lower()}@{dom}"
            )
            graph.add_edge(
                "page",
                f"https://{dom}/about",
                "found_on",
                "email",
                f"{name.lower()}@{dom}",
            )
    graph.upsert_node("domain", "isolated.dev")
    return graph


def test_pagerank_communities_and_shortest_path(tmp_path: Path) -> None:
    graph = _seeded(tmp_path / "graph.db")
    ranked = ga.personalized_pagerank(graph, "alpha.dev", kind="domain", top=5)
    assert ranked is not None
    labels = [row["label"] for row in ranked["ranked"]]
    assert "Alice" in labels[:2]
    scores = [float(row["score"]) for row in ranked["ranked"]]
    assert scores == sorted(scores, reverse=True)
    assert ga.personalized_pagerank(graph, "missing.dev", kind="domain") is None

    comms = ga.communities(graph)
    assert comms["count"] >= 2
    by_label: dict[str, int] = {}
    for idx, comm in enumerate(comms["communities"]):
        for node in comm["nodes"]:
            by_label[str(node["label"])] = idx
    assert by_label["alpha.dev"] == by_label["Alice"]
    assert by_label["beta.dev"] != by_label["alpha.dev"]

    path = ga.shortest_path(
        graph,
        "alpha.dev",
        "alice@alpha.dev",
        from_kind="domain",
        to_kind="email",
    )
    assert path is not None
    assert path["found"] is True
    assert [str(n.get("label")) for n in path["path"]] == [
        "alpha.dev",
        "Alice",
        "alice@alpha.dev",
    ]
    assert path["rels"] == ["employs", "has_email"]

    unreachable = ga.shortest_path(
        graph, "isolated.dev", "alice@alpha.dev", from_kind="domain", to_kind="email"
    )
    assert unreachable is not None
    assert unreachable["found"] is False
    assert (
        ga.shortest_path(graph, "alpha.dev", "ghost@alpha.dev", to_kind="email") is None
    )
    graph.close()


def test_multi_hop_neighbors(tmp_path: Path) -> None:
    graph = _seeded(tmp_path / "graph.db")
    found = graph.multi_hop_neighbors("alpha.dev", kind="domain", hops=2)
    assert found is not None
    by_label = {str(n["label"]): int(n["depth"]) for n in found["neighbors"]}
    assert by_label["Alice"] == 1
    assert by_label["alice@alpha.dev"] == 2
    assert "carol@beta.dev" not in by_label
    graph.close()


def test_graph_api_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "out"
    state = tmp_path / "state"
    out.mkdir(parents=True)
    graph = _seeded(out / "graph.db")
    graph.close()
    token = lifecycle.issue_token(state)
    httpd = api.create_server(out, state, "127.0.0.1", 0, token, threading.Event())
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
        ranked = client.pagerank("alpha.dev", kind="domain", top=3)
        assert ranked["seed"]["label"] == "alpha.dev"
        assert ranked["ranked"]
        comms = client.communities(limit=5)
        assert comms["count"] >= 2
        path = client.graph_path(
            "alpha.dev", "alice@alpha.dev", from_kind="domain", to_kind="email"
        )
        assert path["found"] is True
        hops = client.neighbors("alpha.dev", kind="domain", hops=2)
        assert hops["neighbors"]
        assert (
            main(
                [
                    "--state-dir",
                    str(state),
                    "pagerank",
                    "alpha.dev",
                    "--kind",
                    "domain",
                    "--top",
                    "2",
                ]
            )
            == 0
        )
        printed = json.loads(capsys.readouterr().out)
        assert printed["seed"]["label"] == "alpha.dev"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=10)
