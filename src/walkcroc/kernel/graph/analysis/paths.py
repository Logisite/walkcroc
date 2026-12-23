"""Shortest-path queries over the store snapshot."""

from __future__ import annotations

from typing import Any

from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph.analysis.snapshot import load


def shortest_path(
    graph: GraphDB,
    from_label: str,
    to_label: str,
    from_kind: str | None = None,
    to_kind: str | None = None,
) -> dict[str, Any] | None:
    """Shortest unweighted path between two nodes, with edge relations."""
    src = graph.resolve(from_label, from_kind)
    dst = graph.resolve(to_label, to_kind)
    if src is None or dst is None:
        return None
    src_id, dst_id = src[0], dst[0]
    built, views, rel_of = load(graph)
    if src_id not in built or dst_id not in built:
        return None
    path = built.shortest(src_id, dst_id)
    if path is None:
        return {
            "found": False,
            "path": [],
            "rels": [],
            "from": {"id": src_id, "kind": src[1], "label": src[2]},
            "to": {"id": dst_id, "kind": dst[1], "label": dst[2]},
        }
    rels = [rel_of.get((path[i], path[i + 1]), "") for i in range(len(path) - 1)]
    return {
        "found": True,
        "path": [views.get(nid, {"id": nid}) for nid in path],
        "rels": rels,
    }
