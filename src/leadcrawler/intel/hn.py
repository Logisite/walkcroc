"""Hacker News intelligence via the Algolia HN API.

Three entry points, all depositing account(person) -has_email-> email
edges with the comment URL as provenance:

- by_name:      comments mentioning a person/company name
- by_domain:    comments containing @<domain> (finds colleagues' posts
                that name-search misses)
- by_username:  a HN user's own comments (author filter via query)

Algolia indexes full comment text, so an email printed in a 2019
comment is still here — HN is an inadvertent permanent email archive
for its power users, which is exactly how Suchintan's company address
was corroborated.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _search(query: str, tags: str = "comment", hits: int = 40, timeout: int = 25) -> list[dict]:
    url = "https://hn.algolia.com/api/v1/search_by_date?" + urllib.parse.urlencode(
        {"query": query, "tags": tags, "hitsPerPage": hits})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r).get("hits", [])


def _deposit_hits(graph, hits: list[dict], source_label: str) -> dict:
    stats = {"hits": len(hits), "emails": 0, "errors": []}
    for h in hits:
        author = h.get("author") or "unknown"
        body = re.sub(r"<[^>]+>", " ", (h.get("comment_text") or "") + " " + (h.get("story_text") or ""))
        src = f"https://news.ycombinator.com/item?id={h.get('objectID','')}"
        graph.upsert_node("account", f"hn:{author}", {"platform": "hackernews"})
        for em in sorted(set(_EMAIL_RE.findall(body))):
            graph.add_edge("account", f"hn:{author}", "has_email", "email", em.lower(), src)
            stats["emails"] += 1
    return stats


def search_by_name(graph, name: str, hits: int = 40) -> dict:
    try:
        return {**_deposit_hits(graph, _search(name, hits=hits), name), "query": name}
    except Exception as e:  # noqa: BLE001
        return {"query": name, "emails": 0, "errors": [type(e).__name__]}


def search_by_domain(graph, domain: str, hits: int = 40) -> dict:
    q = f"@{domain}"
    try:
        return {**_deposit_hits(graph, _search(q, hits=hits), q), "query": q}
    except Exception as e:  # noqa: BLE001
        return {"query": q, "emails": 0, "errors": [type(e).__name__]}


def search_by_username(graph, username: str, hits: int = 40) -> dict:
    q = username
    try:
        found = _search(q, tags=f"comment,author_{username}", hits=hits)
        if not found:
            found = _search(q, tags="comment", hits=hits)
        return {**_deposit_hits(graph, found, q), "query": q}
    except Exception as e:  # noqa: BLE001
        return {"query": q, "emails": 0, "errors": [type(e).__name__]}
