"""NetworkX snapshot seam: typed graph wrapper and store loading."""

from __future__ import annotations

import importlib
from collections import deque
from itertools import islice
from typing import Any, cast

import networkx as nx

from walkcroc.kernel.graph import GraphDB


class NxGraph:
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

    def components(self) -> list[set[int]]:
        found = nx.connected_components(self._g)
        return [{int(n) for n in group} for group in found]

    def subgraph(self, nodes: set[int]) -> NxGraph:
        scoped: Any = nx.Graph(self._g.subgraph(set(nodes)))
        return NxGraph(scoped)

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

    def global_pagerank(self, alpha: float = 0.85) -> dict[int, float]:
        module = importlib.import_module(
            "networkx.algorithms.link_analysis.pagerank_alg"
        )
        solver = getattr(module, "_pagerank_python", None)
        if solver is None:
            return _power_pagerank(self.adjacency(), -1, alpha)
        solved = solver(self._g, alpha=alpha, max_iter=100, tol=1e-6)
        return {int(k): float(v) for k, v in cast(dict[Any, Any], solved).items()}

    def louvain(self) -> list[set[int]]:
        found = nx.community.louvain_communities(self._g, seed=42)
        return [{int(n) for n in group} for group in found]

    def label_propagation(self) -> list[set[int]]:
        found = nx.community.label_propagation_communities(self._g)
        return [{int(n) for n in group} for group in found]

    def k_cliques(self, k: int) -> list[set[int]]:
        found = nx.community.k_clique_communities(self._g, k)
        return [{int(n) for n in group} for group in found]

    def adamic_adar_among(
        self, kinds: set[str], limit: int
    ) -> list[tuple[int, int, float]]:
        wanted = [n for n in self._g.nodes if self._g.nodes[n].get("kind") in kinds]
        scope: Any = self._g.subgraph(wanted)
        pairs = list(islice(nx.non_edges(scope), max(1, int(limit)) * 50))
        scored = [
            (int(u), int(v), float(p))
            for u, v, p in nx.adamic_adar_index(scope, pairs)
            if p > 0
        ]
        scored.sort(key=lambda item: (-item[2], item[0], item[1]))
        return scored[: int(limit)]

    def betweenness(self) -> dict[int, float]:
        found = nx.betweenness_centrality(self._g)
        return {int(k): float(v) for k, v in found.items()}

    def core_numbers(self) -> dict[int, int]:
        found = nx.core_number(self._g)
        return {int(k): int(v) for k, v in found.items()}

    def eigenvector(self) -> dict[int, float]:
        found = nx.eigenvector_centrality(self._g, max_iter=500)
        return {int(k): float(v) for k, v in found.items()}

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


def node_view(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": int(raw["id"]),
        "kind": str(raw["kind"]),
        "label": str(raw["label"]),
        "props": raw.get("props") or {},
    }


def load(
    graph: GraphDB,
) -> tuple[NxGraph, dict[int, dict[str, Any]], dict[tuple[int, int], str]]:
    """One store snapshot -> (graph, id->view, (src,dst)->rel)."""
    snap = graph.snapshot()
    built = NxGraph()
    views: dict[int, dict[str, Any]] = {}
    for raw in cast(list[dict[str, Any]], snap["nodes"]):
        view = node_view(raw)
        views[int(raw["id"])] = view
        built.add_node(view)
    rel_of: dict[tuple[int, int], str] = {}
    for edge in cast(list[dict[str, Any]], snap["edges"]):
        a, b = int(edge["src"]), int(edge["dst"])
        rel_of.setdefault((a, b), str(edge["rel"]))
        rel_of.setdefault((b, a), str(edge["rel"]))
        built.add_edge(a, b, str(edge["rel"]))
    return built, views, rel_of


def build_graph(graph: GraphDB) -> NxGraph:
    """Load a NetworkX graph from the store snapshot."""
    built, _views, _rels = load(graph)
    return built
