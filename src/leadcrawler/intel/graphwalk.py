"""Relationship walking over the graph: the "walk every relationship" layer.

expand() does a bounded BFS from seed nodes (domains/companies) over
graph edges in both directions and returns *hints* for the next intel
round: GitHub orgs to collect, person names to HN-search, domains to
crawl. This is how one homepage email turns into a whole org chart:

    domain -> repo (has_repo) -> contributor persons -> their other
    repos -> other orgs -> more persons -> their emails...

Caps are enforced by the caller (config.graph_expand_cap counts new
nodes visited); depth defaults to 2 (seed -> neighbours -> neighbours'
neighbours) so a single seed cannot explode into the whole graph.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def expand(graph, seed_labels: list[tuple[str, str]], depth: int = 2, cap: int = 40) -> dict:
    """BFS from (kind,label) seeds. Returns hint lists + visited count."""
    visited: set[int] = set()
    frontier: list[int] = []
    for kind, label in seed_labels:
        nid = graph.node_id(kind, label)
        if nid is not None and nid not in visited:
            visited.add(nid)
            frontier.append(nid)
        if kind == "domain":
            # entry point: every email node at this domain joins the frontier
            for e in graph.emails_for_domain(label):
                if e["id"] not in visited:
                    visited.add(e["id"])
                    frontier.append(e["id"])

    github_orgs: set[str] = set()
    domains: set[str] = set()
    people: set[str] = set()
    companies: set[str] = set()

    def harvest(node: dict) -> None:
        kind, label = node["kind"], node["label"]
        if kind == "account" and label.startswith("github:"):
            login = label[7:]
            # orgs collected via has_repo edges are orgs; heuristics:
            # caller filters by trying collect_org (404s are cheap-ish)
            github_orgs.add(login)
        elif kind == "domain":
            domains.add(label)
        elif kind == "person":
            people.add(label)
        elif kind == "company":
            companies.add(label)

    for n in frontier:
        nd = graph.node(n)
        if nd:
            harvest(nd)

    for _level in range(max(0, depth)):
        nxt: list[int] = []
        for nid in frontier:
            for nb in graph.neighbors(nid, direction="both"):
                harvest(nb)
                if nb["id"] not in visited:
                    visited.add(nb["id"])
                    nxt.append(nb["id"])
                    if len(visited) >= cap:
                        break
            if len(visited) >= cap:
                break
        frontier = nxt
        if not frontier or len(visited) >= cap:
            break

    return {
        "visited": len(visited),
        "github_orgs": sorted(github_orgs),
        "domains": sorted(domains),
        "people": sorted(people),
        "companies": sorted(companies),
    }
