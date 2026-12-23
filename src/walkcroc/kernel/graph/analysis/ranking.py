"""Ranking algorithms: PageRank, betweenness, k-core, eigenvector."""

from __future__ import annotations

from collections import Counter
from typing import Any

from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph.analysis.snapshot import load


def personalized_pagerank(
    graph: GraphDB,
    label: str,
    kind: str | None = None,
    top: int = 20,
) -> dict[str, Any] | None:
    """Rank nodes by closeness to a seed node (domain/company/person)."""
    resolved = graph.resolve(label, kind)
    if resolved is None:
        return None
    seed_id, _, _, _ = resolved
    built, views, _rels = load(graph)
    if seed_id not in built:
        return None
    component = built.component_of(seed_id)
    scoped = built.subgraph(component) if len(component) < built.node_count() else built
    scores = scoped.pagerank_scores(seed_id)
    ranked: list[dict[str, Any]] = []
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    for node_id, score in ordered:
        if node_id == seed_id:
            continue
        view = views.get(node_id)
        if view is None:
            continue
        ranked.append({**view, "score": round(float(score), 6)})
        if len(ranked) >= max(1, int(top)):
            break
    seed_view = views.get(seed_id, {})
    return {"seed": seed_view, "ranked": ranked}


def domain_signals(graph: GraphDB) -> dict[str, dict[str, float]]:
    """PageRank and community size per domain, consumed by the scheduler."""
    built, views, _rels = load(graph)
    ranks = built.global_pagerank()
    community_size: dict[int, int] = {}
    for group in built.louvain():
        for node_id in group:
            community_size[node_id] = len(group)
    out: dict[str, dict[str, float]] = {}
    for node_id, view in views.items():
        if view["kind"] != "domain":
            continue
        out[view["label"]] = {
            "pagerank": round(ranks.get(node_id, 0.0), 8),
            "community": float(community_size.get(node_id, 0)),
        }
    return out


def bridges(graph: GraphDB, top: int = 20) -> dict[str, Any]:
    """Betweenness centrality: nodes that connect otherwise separate groups."""
    built, views, _rels = load(graph)
    scores = built.betweenness()
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    rows = [
        {**views[node_id], "score": round(score, 6)}
        for node_id, score in ordered
        if node_id in views and score > 0
    ]
    return {"count": len(scores), "bridges": rows[: max(1, int(top))]}


def cores(graph: GraphDB, limit: int = 100) -> dict[str, Any]:
    """K-core decomposition: the densely connected core versus the periphery."""
    built, views, _rels = load(graph)
    numbers = built.core_numbers()
    distribution = Counter(numbers.values())
    max_core = max(numbers.values(), default=0)
    members = [
        {**views[node_id], "core": core}
        for node_id, core in sorted(
            numbers.items(), key=lambda item: (-item[1], item[0])
        )
        if core == max_core and node_id in views
    ]
    return {
        "max_core": max_core,
        "distribution": dict(sorted(distribution.items())),
        "core_nodes": members[: max(1, int(limit))],
    }


def influence(graph: GraphDB, top: int = 20) -> dict[str, Any]:
    """Eigenvector centrality: nodes important because important nodes link them."""
    built, views, _rels = load(graph)
    scores = built.eigenvector()
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    rows = [
        {**views[node_id], "score": round(score, 6)}
        for node_id, score in ordered
        if node_id in views
    ]
    return {"ranked": rows[: max(1, int(top))]}
