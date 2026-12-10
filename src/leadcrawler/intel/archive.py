"""Archive intelligence: Wayback CDX + Common Crawl index deposits.

Both archives preserve pages (and emails) that live sites have deleted.
Recorded reality from this project: archive.org rate-limits hard from
cloud IPs (CDX 503s, snapshot 429s, browser goto timeouts even through
a rotated egress). This module therefore:

- treats every archive error as data (recorded in stats, never fatal),
- deposits page nodes + archived_at edges for whatever it can list,
- leaves content extraction to the fetcher/browser layer (snapshot
  bodies are fetched by the engine when a URL is actually crawled).

Common Crawl side reuses seeds.commoncrawl_seed_urls (index query only;
WARC payload fetching stays in the CC hunt scripts, not the hot path).
"""
from __future__ import annotations

import json
import logging
import urllib.parse
import urllib.request

from . import seeds as seedlib

log = logging.getLogger(__name__)


def wayback_snapshots(domain: str, limit: int = 40, timeout: int = 30) -> dict:
    """CDX listing for a domain. Returns {snapshots:[{ts,url}], errors:[]}."""
    out = {"domain": domain, "snapshots": [], "errors": []}
    url = ("https://web.archive.org/cdx/search/cdx?"
           + urllib.parse.urlencode({"url": f"{domain}/*", "output": "json",
                                     "limit": limit, "filter": "mimetype:text/html",
                                     "collapse": "urlkey"}))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            rows = json.load(r)
    except Exception as e:  # noqa: BLE001 - 503/429/timeout are expected sometimes
        out["errors"].append(f"cdx: {type(e).__name__}")
        return out
    if len(rows) > 1:
        header = rows[0]
        ti, ui = header.index("timestamp"), header.index("original")
        for row in rows[1:]:
            out["snapshots"].append({"ts": row[ti], "url": row[ui]})
    return out


def collect(graph, domain: str, include_commoncrawl: bool = True) -> dict:
    """Deposit archived page nodes for a domain (Wayback + Common Crawl)."""
    stats = {"domain": domain, "wayback": 0, "commoncrawl": 0, "errors": []}
    graph.upsert_node("domain", domain, {})
    wb = wayback_snapshots(domain)
    stats["errors"] += wb["errors"]
    for snap in wb["snapshots"]:
        graph.add_edge("domain", domain, "archived_at", "page", snap["url"],
                       f"web.archive.org/web/{snap['ts']}")
        stats["wayback"] += 1
    if include_commoncrawl:
        try:
            for u in seedlib.commoncrawl_seed_urls(domain, limit=40):
                graph.add_edge("domain", domain, "archived_at", "page", u,
                               "index.commoncrawl.org")
                stats["commoncrawl"] += 1
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"commoncrawl: {type(e).__name__}")
    return stats
