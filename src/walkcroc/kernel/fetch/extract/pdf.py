"""PDF extraction via pdf-oxide (Rust crate, Python bindings).

The native library is imported lazily on first PDF so it stays off the
startup path. Parse, permission and authentication failures degrade to
empty text with a warning, never an exception into the walk: a damaged
or encrypted PDF is recorded by the caller as a page with no yields.
"""

from __future__ import annotations

import logging

from walkcroc.kernel.fetch.extract.emails import PageExtraction, harvest_emails

log = logging.getLogger(__name__)


def is_pdf(content_type: str, body: bytes) -> bool:
    if "application/pdf" in (content_type or "").lower():
        return True
    return body[:5] == b"%PDF-"


def pdf_text(body: bytes, max_pages: int = 50) -> str:
    """Plain text of the first `max_pages` pages, or "" on any failure."""
    if not body:
        return ""
    try:
        import pdf_oxide
    except Exception as e:
        log.warning("pdf-oxide unavailable: %s", e)
        return ""
    try:
        doc = pdf_oxide.PdfDocument.from_bytes(body)
        count = int(doc.page_count)
        pages = range(min(count, max(0, int(max_pages))))
        return "\n".join(doc.extract_text(page) for page in pages)
    except Exception as e:
        log.warning("pdf extraction failed (%s): %s", type(e).__name__, e)
        return ""


def extract_from_pdf(
    body: bytes, crawl_domain: str, max_pages: int = 50
) -> PageExtraction:
    """Full extraction for one fetched PDF. Never raises on bad PDFs."""
    out = PageExtraction()
    text = pdf_text(body, max_pages)
    out.text = " ".join(text.split())
    out.emails = harvest_emails(text, crawl_domain, source="pdf")
    return out
