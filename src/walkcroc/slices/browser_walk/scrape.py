"""One-page scrape on an already-open browser: settle, scroll, harvest."""

from __future__ import annotations

from typing import Any

from walkcroc.slices.browser_walk.render import BrowserLike
from walkcroc.slices.browser_walk.visit import visit_page


def scrape_page(
    browser: BrowserLike,
    url: str,
    settle_ms: float = 4000,
    scroll_steps: int = 6,
) -> dict[str, Any]:
    """Render one URL and return status/title/text/links/emails.

    Raises RuntimeError when every render attempt failed so callers
    record one structured failure instead of an empty page.
    """
    rec: dict[str, Any] = {"url": url, "errors": []}
    ctx = browser.new_context()
    try:
        links = visit_page(
            ctx,
            url,
            rec,
            capture_dir=None,
            settle_ms=settle_ms,
            scroll_steps=scroll_steps,
            capture_text=True,
        )
    finally:
        ctx.close()
    if rec.get("errors") and "final_url" not in rec:
        raise RuntimeError(str(rec["errors"][-1])[:300])
    return {
        "url": url,
        "final_url": str(rec.get("final_url") or url),
        "status": rec.get("status"),
        "title": str(rec.get("title") or ""),
        "text": str(rec.get("text") or ""),
        "links": links,
        "emails": [str(e) for e in rec.get("emails") or []],
    }
