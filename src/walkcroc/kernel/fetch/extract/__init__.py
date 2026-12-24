"""Document extraction by format: HTML pages and PDFs.

One dispatcher so walkers never branch on mime type themselves:
`extract_document(content_type, body, ...)` picks the format
behaviour (html, pdf) and returns the same `PageExtraction` shape.
The submodules are split by what is extracted, never by layer.
"""

from __future__ import annotations

from walkcroc.kernel.fetch.extract.emails import (
    EMAIL_RE,
    FoundEmail,
    PageExtraction,
    _classify,
    add_email,
    cf_decode,
    classify,
    classify_hits,
    context,
    deobfuscate,
    harvest_emails,
    harvest_hits,
    registrable_match,
)
from walkcroc.kernel.fetch.extract.html import extract_from_html
from walkcroc.kernel.fetch.extract.pdf import extract_from_pdf, is_pdf, pdf_text

__all__ = [
    "EMAIL_RE",
    "FoundEmail",
    "PageExtraction",
    "_classify",
    "add_email",
    "cf_decode",
    "classify",
    "classify_hits",
    "context",
    "deobfuscate",
    "extract_document",
    "extract_from_html",
    "extract_from_pdf",
    "harvest_emails",
    "harvest_hits",
    "is_pdf",
    "pdf_text",
    "registrable_match",
]


def extract_document(
    content_type: str,
    body: bytes,
    crawl_domain: str,
    base_url: str = "",
    max_pdf_pages: int = 50,
) -> PageExtraction:
    """Extract from one fetched document, dispatching on format."""
    if is_pdf(content_type, body):
        return extract_from_pdf(body, crawl_domain, max_pdf_pages)
    return extract_from_html(body.decode("utf-8", "ignore"), crawl_domain, base_url)
