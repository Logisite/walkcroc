"""Graphwalk slice: bounded BFS hints written back as frontier seeds."""

from __future__ import annotations

from typing import Any

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.graphdb import GraphDB


def _seed_frontier(
    graph: GraphDB,
    seed_labels: list[tuple[str, str]],
    visited: set[int],
    frontier: list[int],
) -> None:
    for kind, label in seed_labels:
        nid = graph.node_id(kind, label)
        if nid is not None and nid not in visited:
            visited.add(nid)
            frontier.append(nid)
        if kind == "domain":
            for e in graph.emails_for_domain(label):
                if e["id"] not in visited:
                    visited.add(e["id"])
                    frontier.append(e["id"])


def _harvest_into(node: dict[str, Any], acc: dict[str, set[str]]) -> None:
    kind, label = node["kind"], node["label"]
    if kind == "account" and isinstance(label, str) and label.startswith("github:"):
        acc["github_orgs"].add(label[7:])
    elif kind == "domain":
        acc["domains"].add(label)
    elif kind == "person":
        acc["people"].add(label)
    elif kind == "company":
        acc["companies"].add(label)


def _bfs_levels(
    graph: GraphDB,
    frontier: list[int],
    depth: int,
    cap: int,
    visited: set[int],
    acc: dict[str, set[str]],
) -> None:
    for _level in range(max(0, depth)):
        nxt: list[int] = []
        for nid in frontier:
            for nb in graph.neighbors(nid, direction="both"):
                _harvest_into(nb, acc)
                if nb["id"] not in visited:
                    visited.add(nb["id"])
                    nxt.append(nb["id"])
                    if len(visited) >= cap:
                        break
            if len(visited) >= cap:
                break
        frontier[:] = nxt
        if not frontier or len(visited) >= cap:
            break


def _expand(
    graph: GraphDB, seed_labels: list[tuple[str, str]], depth: int, cap: int
) -> dict[str, Any]:
    visited: set[int] = set()
    frontier: list[int] = []
    _seed_frontier(graph, seed_labels, visited, frontier)
    acc: dict[str, set[str]] = {
        "github_orgs": set(),
        "domains": set(),
        "people": set(),
        "companies": set(),
    }
    for n in frontier:
        nd = graph.node(n)
        if nd:
            _harvest_into(nd, acc)
    _bfs_levels(graph, frontier, depth, cap, visited, acc)
    return {
        "visited": len(visited),
        "github_orgs": sorted(acc["github_orgs"]),
        "domains": sorted(acc["domains"]),
        "people": sorted(acc["people"]),
        "companies": sorted(acc["companies"]),
    }


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    depth = int(getattr(ctx.config, "graph_expand_depth", 0) or 0)
    cap = int(getattr(ctx.config, "graph_expand_cap", 40) or 40)
    if depth <= 0:
        return result
    for domain in sorted(ctx.seeds):
        if ctx.stop.is_set():
            break
        hints = _expand(
            ctx.graph, [("domain", domain), ("company", domain)], depth, cap
        )
        result.pages += int(hints["visited"])
        for org in hints["github_orgs"]:
            ctx.graph.add_edge(
                "domain", domain, "mentions", "account", f"github:{org}", "graphwalk"
            )
            result.emails += 1
        new_domains = [d for d in hints["domains"] if d != domain]
        if new_domains:
            ctx.frontier.register_domains(new_domains)
            result.pages += len(new_domains)
    return result
