"""Grouping algorithms: Louvain, label propagation, clique percolation."""

from __future__ import annotations

from collections import Counter
from typing import Any

from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph.analysis.snapshot import load

_PERSON_KINDS = frozenset({"email", "person", "account"})


def communities(graph: GraphDB, limit: int = 20, node_cap: int = 100) -> dict[str, Any]:
    """Louvain communities, largest first (deterministic seed)."""
    built, views, _rels = load(graph)
    if built.node_count() == 0:
        return {"count": 0, "communities": []}
    found = built.louvain()
    found.sort(key=lambda group: (-len(group), min(group) if group else 0))
    out: list[dict[str, Any]] = []
    for group in found[: max(1, int(limit))]:
        nodes = [views[nid] for nid in sorted(group) if nid in views]
        out.append(
            {
                "size": len(group),
                "truncated": len(nodes) > int(node_cap),
                "nodes": nodes[: int(node_cap)],
            }
        )
    return {"count": len(found), "communities": out}


def label_communities(graph: GraphDB, limit: int = 20) -> dict[str, Any]:
    """Label propagation classifies unlabelled email/person nodes.

    Each propagated group votes with the deposit kinds already present;
    unclassified members inherit the majority and the vote is scored
    against the known members so the inference stays measurable.
    """
    built, views, _rels = load(graph)
    inferred: list[dict[str, Any]] = []
    agree = 0
    known_total = 0
    for group in built.label_propagation():
        votes: Counter[str] = Counter()
        unlabelled: list[int] = []
        for node_id in group:
            view = views.get(node_id, {})
            if view.get("kind") not in _PERSON_KINDS:
                continue
            props: dict[str, Any] = view.get("props") or {}
            kind = str(props.get("kind") or "")
            if kind and kind != "unclassified":
                votes[kind] += 1
            else:
                unlabelled.append(node_id)
        if not votes:
            continue
        best, count = votes.most_common(1)[0]
        agree += count
        known_total += sum(votes.values())
        for node_id in unlabelled:
            view = views[node_id]
            inferred.append({"id": node_id, "label": view["label"], "kind": best})
    return {
        "groups": len(built.label_propagation()),
        "inferred_count": len(inferred),
        "inferred": inferred[: max(1, int(limit))],
        "agreement": round(agree / known_total, 4) if known_total else None,
    }


def cliques(graph: GraphDB, k: int = 3, limit: int = 20) -> dict[str, Any]:
    """Clique percolation: overlapping teams of at least k-clique density."""
    built, views, _rels = load(graph)
    found = built.k_cliques(max(2, int(k)))
    found.sort(key=lambda group: (-len(group), min(group) if group else 0))
    out = [
        {
            "size": len(group),
            "nodes": [views[nid] for nid in sorted(group) if nid in views][:100],
        }
        for group in found[: max(1, int(limit))]
    ]
    return {"k": max(2, int(k)), "count": len(found), "cliques": out}
