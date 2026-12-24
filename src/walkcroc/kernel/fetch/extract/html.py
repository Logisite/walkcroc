"""HTML extraction: title, visible text, hrefs, cfemail attributes."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import unquote, urljoin

from walkcroc.kernel.fetch.extract.emails import (
    EMAIL_RE,
    PageExtraction,
    add_email,
    cf_decode,
    classify_hits,
    harvest_hits,
)

if TYPE_CHECKING:
    from selectolax.lexbor import LexborHTMLParser


def _parse_doc(html_text: str) -> LexborHTMLParser | None:
    if not html_text:
        return None
    try:
        from selectolax.lexbor import LexborHTMLParser as _Parser
    except Exception:
        return None
    try:
        return _Parser(html_text)
    except Exception:
        return None


def _source_text(doc: LexborHTMLParser | None, html_text: str) -> tuple[str, str]:
    if doc is not None:
        title_node = doc.css_first("title")
        title = title_node.text().strip() if title_node is not None else ""
        body = doc.body
        if body is not None:
            return title, body.text(separator=" ")
        return title, doc.text(separator=" ")
    return "", re.sub(r"<[^>]+>", " ", html_text or "")


def _harvest_hrefs(
    doc: LexborHTMLParser, base_url: str, hits: dict[str, str], links: list[str]
) -> None:
    for a in doc.css("a[href]"):
        raw_href = a.attributes.get("href")
        href = raw_href.strip() if isinstance(raw_href, str) else ""
        if href.lower().startswith("mailto:"):
            for e in EMAIL_RE.findall(unquote(href[7:])):
                add_email(hits, e, "mailto")
        elif href and not href.startswith(("#", "javascript:", "data:", "tel:")):
            links.append(urljoin(base_url, href))


def _harvest_cfemail(doc: LexborHTMLParser, hits: dict[str, str]) -> None:
    for el in doc.css("[data-cfemail]"):
        cf_val = el.attributes.get("data-cfemail")
        decoded = cf_decode(cf_val if isinstance(cf_val, str) else "")
        if "@" in decoded:
            add_email(hits, decoded, "cfemail")


def extract_from_html(
    html_text: str, crawl_domain: str, base_url: str = ""
) -> PageExtraction:
    """Full extraction for one fetched page. Never raises on bad HTML."""
    out = PageExtraction()
    doc = _parse_doc(html_text)
    out.title, text = _source_text(doc, html_text)
    text = re.sub(r"\s+", " ", text)
    out.text = text

    hits = harvest_hits(text)
    if doc is not None:
        _harvest_hrefs(doc, base_url, hits, out.links)
        _harvest_cfemail(doc, hits)
    out.emails = classify_hits(hits, text, crawl_domain)
    return out
