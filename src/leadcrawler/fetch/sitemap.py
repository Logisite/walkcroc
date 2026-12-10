"""Sitemap discovery: /sitemap.xml + sitemapindex recursion.

Sitemaps are the single highest-density page list a site publishes.
The engine seeds its BFS queue from sitemap URLs (priority-filtered)
before following homepage links, so about/team/contact pages buried
three clicks deep still get crawled within the page budget.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

log = logging.getLogger(__name__)

_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_sitemap_text(text: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, child_sitemap_urls) for one sitemap document."""
    pages: list[str] = []
    children: list[str] = []
    if not text:
        return pages, children
    try:
        root = ET.fromstring(text.encode("utf-8", "ignore"))
    except Exception:
        return pages, children
    kind = _localname(root.tag)
    for el in root.iter():
        if _localname(el.tag) == "loc" and el.text:
            loc = el.text.strip()
            if kind == "sitemapindex":
                children.append(loc)
            else:
                pages.append(loc)
    return pages, children


def discover_sitemap_urls(origin: str, fetch_text, max_children: int = 12, max_total: int = 400) -> list[str]:
    """Fetch <origin>/sitemap.xml, recurse one level into indexes.

    Returns URLs on the same origin only.
    """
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
        try:
            sub = fetch_text(child)
        except Exception:
            continue
        sub_pages, _ = parse_sitemap_text(sub or "")
        out.extend(u for u in sub_pages if urlparse(u).netloc == host)
    return out[:max_total]
