"""Email kind stamping at deposit and classification backfill."""

import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import SliceContext
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB


@pytest.fixture(name="ctx")
def _ctx(tmp_path: Path) -> Iterator[SliceContext]:
    ctx = SliceContext(
        graph=GraphDB(tmp_path / "graph.db"),
        frontier=Frontier(tmp_path / "frontier.db"),
        seeds={"example.dev"},
        config=CrawlConfig(out_dir=tmp_path),
        out_dir=tmp_path,
    )
    yield ctx
    ctx.close()


def test_deposit_stamps_kind_on_page_and_person_edges(ctx: SliceContext) -> None:
    assert ctx.deposit_email(
        "Alice@Example.Dev", "https://example.dev/about", person="Alice"
    )
    assert ctx.deposit_email("bob@gmail.com", "https://example.dev/team")
    alice = ctx.graph.neighborhood("alice@example.dev")
    assert alice is not None
    assert alice["props"]["kind"] == "personal"
    bob = ctx.graph.neighborhood("bob@gmail.com")
    assert bob is not None
    assert bob["props"]["kind"] == "personal_freemail"
    dist = ctx.graph.kind_distribution()
    assert dist.get("unclassified", 0) == 0
    assert dist.get("personal", 0) == 1
    assert dist.get("personal_freemail", 0) == 1


def test_deposit_rejects_generic_without_node(ctx: SliceContext) -> None:
    with tempfile.TemporaryDirectory():
        assert not ctx.deposit_email("info@example.dev", "https://example.dev/")
    assert ctx.graph.neighborhood("info@example.dev") is None


def test_direct_graph_writes_stamp_fallback_kind(ctx: SliceContext) -> None:
    ctx.graph.add_edge(
        "page", "https://elsewhere.dev/", "found_on", "email", "someone@elsewhere.dev"
    )
    ctx.graph.add_edge(
        "account", "hn:someone", "has_email", "email", "someone@gmail.com"
    )
    dist = ctx.graph.kind_distribution()
    assert dist.get("unclassified", 0) == 0
    assert dist.get("third_party", 0) == 1
    assert dist.get("personal_freemail", 0) == 1


def test_deposit_personal_for_registered_non_seed_domain(ctx: SliceContext) -> None:
    ctx.frontier.register_domains(["discovered.dev"])
    assert ctx.deposit_email("matej@discovered.dev", "https://discovered.dev/team")
    node = ctx.graph.neighborhood("matej@discovered.dev")
    assert node is not None
    assert node["props"]["kind"] == "personal"


def test_deposit_third_party_for_unregistered_domain(ctx: SliceContext) -> None:
    assert ctx.deposit_email("x@unknown.dev", "https://example.dev/about")
    node = ctx.graph.neighborhood("x@unknown.dev")
    assert node is not None
    assert node["props"]["kind"] == "third_party"


def test_known_domain_matches_subdomain_of_registered(ctx: SliceContext) -> None:
    ctx.frontier.register_domains(["parent.dev"])
    assert ctx.frontier.known_domain("mail.parent.dev")
    assert not ctx.frontier.known_domain("unrelated.dev")
