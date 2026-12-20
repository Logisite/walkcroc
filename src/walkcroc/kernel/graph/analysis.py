"""Graph algorithms over a snapshot of the store (NetworkX).

Results are computed on demand from a snapshot; nothing here is
persisted, so analysis can never drift from the graph. The three
load-bearing algorithms: personalized PageRank seeded at a
domain/company (who matters most to this org), Louvain communities
(accounts/emails/repos that form one organisation), and shortest
paths (how a person connects to a company, and through whom).

NetworkX ships incomplete type stubs, so every library call sits
behind the small _NxGraph adapter below: typed signatures outside,
casts at the boundary inside. Algorithms never touch nx types.
"""

from __future__ import annotations

import importlib
from collections import deque
from typing import Any, cast

import networkx as nx

from walkcroc.kernel.graph import GraphDB


class _NxGraph:
    """Typed seam over networkx.Graph (nodes are int ids)."""

    def __init__(
        self, raw: nx.Graph[int, dict[str, Any], dict[str, Any]] | None = None
    ) -> None:
        self._g: Any = raw if raw is not None else nx.Graph()

    def add_node(self, view: dict[str, Any]) -> None:
        self._g.add_node(
            int(view["id"]),
            kind=str(view["kind"]),
            label=str(view["label"]),
            props=view.get("props") or {},
        )

    def add_edge(self, src: int, dst: int, rel: str) -> None:
        self._g.add_edge(int(src), int(dst), rel=rel)

    def __contains__(self, node: int) -> bool:
        return bool(self._g.__contains__(int(node)))

    def node_count(self) -> int:
        return int(self._g.number_of_nodes())

    def adjacency(self) -> dict[int, list[int]]:
        raw: dict[Any, Any] = {}
        for node in self._g.nodes:
            raw[int(node)] = [int(o) for o in self._g.neighbors(node)]
        return raw

    def component_of(self, seed: int) -> set[int]:
        found = nx.node_connected_component(self._g, int(seed))
        return {int(n) for n in cast(Any, found)}

    def subgraph(self, nodes: set[int]) -> _NxGraph:
        scoped: Any = nx.Graph(self._g.subgraph(set(nodes)))
        return _NxGraph(scoped)

    def pagerank_scores(self, seed: int, alpha: float = 0.85) -> dict[int, float]:
        """Personalized PageRank: NetworkX pure-Python solver if present.

        nx.pagerank defaults to the scipy solver; dragging scipy/numpy
        in for one ranking on a crawler host is poor weight. NetworkX
        ships _pagerank_python with the identical power-iteration
        formula; fall back to the local iteration if a future release
        drops it.
        """
        module = importlib.import_module(
            "networkx.algorithms.link_analysis.pagerank_alg"
        )
        solver = getattr(module, "_pagerank_python", None)
        nodes = [int(n) for n in self._g.nodes]
        personalization = {n: (1.0 if n == seed else 0.0) for n in nodes}
        if solver is None:
            return _power_pagerank(self.adjacency(), seed, alpha)
        solved = solver(
            self._g,
            alpha=alpha,
            personalization=personalization,
            max_iter=100,
            tol=1e-6,
        )
        return {int(k): float(v) for k, v in cast(dict[Any, Any], solved).items()}

    def louvain(self) -> list[set[int]]:
        found = nx.community.louvain_communities(self._g, seed=42)
        return [{int(n) for n in group} for group in found]

    def shortest(self, src: int, dst: int) -> list[int] | None:
        """Breadth-first path between two nodes (unweighted, like nx default)."""
        adjacency = self.adjacency()
        previous: dict[int, int] = {}
        seen = {src}
        queue = deque([src])
        while queue:
            node = queue.popleft()
            for neighbor in adjacency.get(node, []):
                if neighbor in seen:
                    continue
                previous[neighbor] = node
                if neighbor == dst:
                    path = [dst]
                    while path[-1] != src:
                        path.append(previous[path[-1]])
                    return path[::-1]
                seen.add(neighbor)
                queue.append(neighbor)
        return None


def _node_view(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(raw["id"]),
        "kind": str(raw["kind"]),
        "label": str(raw["label"]),
        "props": raw.get("props") or {},
    }


def _load(
    graph: GraphDB,
) -> tuple[_NxGraph, dict[int, dict[str, Any]], dict[tuple[int, int], str]]:
    """One store snapshot -> (graph, id->view, (src,dst)->rel)."""
    snap = graph.snapshot()
    built = _NxGraph()
    views: dict[int, dict[str, Any]] = {}
    for raw in cast(list[dict[str, Any]], snap["nodes"]):
        view = _node_view(raw)
        views[int(raw["id"])] = view
        built.add_node(view)
    rel_of: dict[tuple[int, int], str] = {}
    for edge in cast(list[dict[str, Any]], snap["edges"]):
        a, b = int(edge["src"]), int(edge["dst"])
        rel_of.setdefault((a, b), str(edge["rel"]))
        rel_of.setdefault((b, a), str(edge["rel"]))
        built.add_edge(a, b, str(edge["rel"]))
    return built, views, rel_of


def build_graph(graph: GraphDB) -> _NxGraph:
    """Load a NetworkX graph from the store snapshot."""
    built, _views, _rels = _load(graph)
    return built


def _rank_step(
    rank: dict[int, float],
    teleport: dict[int, float],
    adjacency: dict[int, list[int]],
    alpha: float,
) -> dict[int, float]:
    dangling = sum(rank[n] for n in adjacency if not adjacency[n])
    nxt = {
        n: (1.0 - alpha) * teleport[n] + alpha * dangling * teleport[n]
        for n in adjacency
    }
    for src, targets in adjacency.items():
        if not targets:
            continue
        share = alpha * rank[src] / len(targets)
        for dst in targets:
            nxt[dst] += share
    return nxt


def _power_pagerank(
    adjacency: dict[int, list[int]],
    seed_id: int,
    alpha: float = 0.85,
    max_iter: int = 200,
) -> dict[int, float]:
    """Personalized PageRank by power iteration (fallback, no scipy)."""
    if not adjacency:
        return {}
    teleport = {node: (1.0 if node == seed_id else 0.0) for node in adjacency}
    rank = dict(teleport)
    for _ in range(max_iter):
        nxt = _rank_step(rank, teleport, adjacency, alpha)
        delta = sum(abs(nxt[n] - rank[n]) for n in adjacency)
        rank = nxt
        if delta < 1e-10:
            break
    return rank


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
    built, views, _rels = _load(graph)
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


def communities(graph: GraphDB, limit: int = 20, node_cap: int = 100) -> dict[str, Any]:
    """Louvain communities, largest first (deterministic seed)."""
    built, views, _rels = _load(graph)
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
    built, views, rel_of = _load(graph)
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
