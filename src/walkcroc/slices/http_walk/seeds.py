"""Seed discovery: homepage, sitemap (capped, priority-first), Common Crawl."""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Callable
from contextlib import suppress
from typing import cast
from urllib.parse import urlparse

import httpx

FetchText = Callable[[str], str | None]

_LOC_RE = re.compile(r"<loc>\s*([^<]+?)\s*</loc>", re.I)


def base_candidates(domain: str) -> list[str]:
    d = domain.strip().rstrip("/")
    if "://" in d:
        return [d]
    host = d.split(":")[0]
    if ":" in d or d.startswith(("127.", "[::1]")) or host == "localhost":
        return [f"http://{d}"]
    return [f"https://{d}", f"http://{d}"]


def parse_sitemap_text(text: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, child_sitemap_urls) for one sitemap document.

    Regex extraction only: sitemaps come from crawled origins, so no
    XML parser ever touches them (entity-expansion safe by construction).
    """
    if not text:
        return [], []
    locs = _LOC_RE.findall(text)
    if "<sitemapindex" in text.lower():
        return [], locs
    return locs, []


def discover_sitemap_urls(
    origin: str, fetch_text: FetchText, max_children: int = 12, max_total: int = 400
) -> list[str]:
    origin = origin.rstrip("/")
    text = fetch_text(f"{origin}/sitemap.xml")
    if not text:
        return []
    pages, children = parse_sitemap_text(text)
    host = urlparse(origin).netloc
    out = [u for u in pages if urlparse(u).netloc == host]
    for child in children[:max_children]:
        if len(out) >= max_total:
            break
        with suppress(Exception):
            sub = fetch_text(child)
            sub_pages, _ = parse_sitemap_text(sub or "")
            out.extend(u for u in sub_pages if urlparse(u).netloc == host)
    return out[:max_total]


def _cc_latest_index() -> str | None:
    try:
        with httpx.Client(timeout=30) as client:
            resp = client.get(
                "https://index.commoncrawl.org/collinfo.json",
                headers={"User-Agent": "Mozilla/5.0 (lead-research)"},
            )
            resp.raise_for_status()
            data: object = resp.json()
    except Exception:
        return None
    if isinstance(data, list) and data:
        first = cast(dict[str, object], data[0]) if isinstance(data[0], dict) else {}
        idx = first.get("id")
        return idx if isinstance(idx, str) else None
    return None


def commoncrawl_seed_urls(
    domain: str, priority_re: re.Pattern[str], limit: int = 20
) -> list[str]:
    index = _cc_latest_index()
    if not index:
        return []
    query = urllib.parse.quote(domain + "/*")
    url = (
        f"https://index.commoncrawl.org/{index}-index"
        f"?url={query}&output=json&limit=400&filter=status:200"
    )
    try:
        with httpx.Client(timeout=40) as client:
            resp = client.get(
                url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"}
            )
            resp.raise_for_status()
            raw = resp.text
    except Exception:
        return []
    records: list[str] = []
    for raw_line in raw.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        with suppress(Exception):
            loaded: object = json.loads(stripped)
            if isinstance(loaded, dict):
                found = cast(dict[str, object], loaded).get("url")
                if isinstance(found, str):
                    records.append(found)
    records.sort(key=lambda u: (0 if priority_re.search(u) else 1, u))
    return records[:limit]


def seed_urls(
    domain: str,
    origin: str,
    fetch_text: FetchText,
    priority_re: re.Pattern[str],
    cc_cache: dict[str, list[str]],
    with_commoncrawl: bool,
) -> list[tuple[int, str, int]]:
    seeds: list[tuple[int, str, int]] = [(100, origin + "/", 0)]
    sm_urls: list[str] = []
    with suppress(Exception):
        sm_urls = discover_sitemap_urls(origin, fetch_text)
    sm_urls.sort(key=lambda u: (0 if priority_re.search(u) else 1, u))
    seeds.extend((80 if priority_re.search(u) else 40, u, 1) for u in sm_urls[:20])
    if with_commoncrawl and len(sm_urls) < 5 and domain not in cc_cache:
        with suppress(Exception):
            cc_cache[domain] = commoncrawl_seed_urls(domain, priority_re)
    seeds.extend(
        (60 if priority_re.search(u) else 30, u, 1) for u in cc_cache.get(domain, [])
    )
    return seeds
