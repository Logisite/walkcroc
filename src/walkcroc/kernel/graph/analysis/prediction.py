"""Link prediction and component merge candidates for reorg."""

from __future__ import annotations

from typing import Any

from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph.analysis.snapshot import load

_MERGE_KINDS = frozenset({"email", "person", "account"})


def merge_candidates(graph: GraphDB, limit: int = 20) -> dict[str, Any]:
    """Connected components plus scored Adamic-Adar pairs to merge.

    Duplicate people appear as separate components across HN, GitHub and
    registry sources; Adamic-Adar ranks the pairs that share rare
    neighbours, so the reorg report can propose merges with a score.
    """
    built, views, _rels = load(graph)
    components = built.components()
    sizes = sorted((len(group) for group in components), reverse=True)
    pairs = built.adamic_adar_among(_MERGE_KINDS, limit)
    candidates: list[dict[str, Any]] = []
    for a, b, score in pairs:
        left = views.get(a)
        right = views.get(b)
        if left is None or right is None:
            continue
        candidates.append({"a": left, "b": right, "score": round(float(score), 6)})
    return {
        "components": len(components),
        "component_sizes": sizes[:10],
        "candidates": candidates,
    }
