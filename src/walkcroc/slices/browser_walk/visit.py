"""Per-page visit: render attempts, email harvest, raw link list."""

from __future__ import annotations

import random
import re
from contextlib import suppress
from typing import Any, cast

from walkcroc.slices.browser_walk.render import ContextLike, PageLike, page_emails

_START_RE = re.compile(
    r"(about|team|contact|career|legal|privacy|terms|manifesto|blog|company|imprint|people|join|author)",
    re.I,
)


def _humanise(page: PageLike, rng: random.Random) -> None:
    for _step in range(rng.randint(1, 3)):
        y = rng.randint(200, 600)
        with suppress(Exception):
            page.evaluate(f"window.scrollBy(0, {y})")
        page.wait_for_timeout(rng.randint(200, 700))


def visit_page(
    ctx: ContextLike, url: str, rec: dict[str, Any], rng: random.Random | None = None
) -> list[str]:
    behaviour = rng or random.Random()
    errors = cast(list[str], rec.setdefault("errors", []))
    for attempt in (1, 2):
        rec["attempts"] = attempt
        page = ctx.new_page()
        try:
            page.set_default_timeout(20_000)
            resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            page.wait_for_timeout(1200)
            _humanise(page, behaviour)
            rec.update(
                {
                    "status": getattr(resp, "status", None),
                    "title": page.title(),
                    "emails": sorted(page_emails(page)),
                    "final_url": page.url,
                }
            )
            try:
                links = cast(
                    list[object],
                    page.evaluate(
                        "() => Array.from(document.querySelectorAll('a[href]'))"
                        ".map(a => a.href)"
                    ),
                )
            except Exception:
                links = []
            return [x for x in links if isinstance(x, str)]
        except Exception as e:
            errors.append(str(e)[:200])
        finally:
            with suppress(Exception):
                page.close()
    return []


def priority_candidates(links: list[str], dom_host: str, seen: set[str]) -> list[str]:
    from urllib.parse import urlparse

    cands: list[tuple[int, str]] = []
    for href in links:
        hh = (urlparse(href).hostname or "").lower()
        pp = urlparse(href).path or "/"
        if (hh == dom_host or hh.endswith("." + dom_host)) and href not in seen:
            cands.append((0 if _START_RE.search(pp) else 1, href))
    cands.sort(key=lambda x: x[0])
    return [href for _, href in cands[:20]]
