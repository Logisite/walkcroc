"""Graphwalk slice: hints written back as frontier seeds and mentions."""

from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.slices.registry import run_slices


def test_graphwalk_registers_hint_domains_and_orgs(tmp_path: Path) -> None:
    cfg = CrawlConfig(out_dir=tmp_path, graph_expand_depth=3)
    ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
    g = ctx.graph
    g.upsert_node("domain", "fixture.dev", {})
    g.add_edge(
        "account", "github:acme", "has_repo", "repo", "github:acme/widgets", "fixture"
    )
    g.add_edge(
        "person", "Pat", "authored_commit", "repo", "github:acme/widgets", "fixture"
    )
    g.add_edge("person", "Pat", "has_email", "email", "pat@fixture.dev", "fixture")
    g.add_edge("domain", "fixture.dev", "mentions", "domain", "other.dev", "fixture")

    results = run_slices(ctx, ["graphwalk"])

    assert results["graphwalk"].errors == 0
    assert "other.dev" in ctx.frontier.pending_domains()
    did = g.node_id("domain", "fixture.dev")
    assert did is not None
    orgs = [
        n["label"] for n in g.neighbors(did, rel="mentions") if n["kind"] == "account"
    ]
    assert orgs == ["github:acme"], orgs
    ctx.frontier.close()
    ctx.graph.close()
