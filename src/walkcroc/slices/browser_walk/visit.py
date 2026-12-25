"""Per-page visit: render attempts, email harvest, raw link list."""

from __future__ import annotations

import random
import re
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

from walkcroc.kernel.frontier import url_hash
from walkcroc.slices.browser_walk.render import ContextLike, PageLike, page_emails

_START_RE = re.compile(
    r"(about|team|contact|career|legal|privacy|terms|manifesto|blog|company|imprint|people|join|author)",
    re.I,
)


def _settle_page(page: PageLike, settle_ms: float) -> None:
    """Layered settle: network idle, body present, DOM quiet.

    Every layer is bounded and best-effort: a settle timeout is not a
    visit failure, harvesting proceeds with whatever DOM exists.
    """
    budget = max(1.0, float(settle_ms))
    with suppress(Exception):
        page.wait_for_load_state("networkidle", timeout_ms=budget)
    with suppress(Exception):
        page.wait_for_selector("body", timeout_ms=min(budget, 1500.0))
    with suppress(Exception):
        page.evaluate(
            "() => new Promise(resolve => {"
            "let t; const obs = new MutationObserver(() => {"
            "clearTimeout(t);"
            f"t = setTimeout(() => {{ obs.disconnect(); resolve(true); }}, 250);"
            "});"
            "obs.observe(document.documentElement,"
            "{subtree: true, childList: true, characterData: true,"
            " attributes: true});"
            f"t = setTimeout(() => {{ obs.disconnect(); resolve(false); }},"
            f" {int(budget)});"
            "})"
        )


def _scroll_to_stable(page: PageLike, max_steps: int) -> None:
    """Scroll to the bottom until the page height stops growing."""
    last_height = -1
    for _step in range(max(0, int(max_steps))):
        with suppress(Exception):
            page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(350)
        with suppress(Exception):
            height = int(page.evaluate("document.documentElement.scrollHeight") or 0)
        if height == last_height:
            break
        last_height = height


def _humanise(page: PageLike, rng: random.Random) -> None:
    for _step in range(rng.randint(1, 3)):
        y = rng.randint(200, 600)
        with suppress(Exception):
            page.evaluate(f"window.scrollBy(0, {y})")
        page.wait_for_timeout(rng.randint(200, 700))


def _capture(page: PageLike, capture_dir: Path, url: str) -> None:
    with suppress(Exception):
        capture_dir.mkdir(parents=True, exist_ok=True)
        name = url_hash(url)
        page.screenshot(str(capture_dir / f"{name}.png"))
        (capture_dir / f"{name}.html").write_text(
            page.content(), encoding="utf-8", errors="ignore"
        )


def visit_page(
    ctx: ContextLike,
    url: str,
    rec: dict[str, Any],
    rng: random.Random | None = None,
    capture_dir: Path | None = None,
    settle_ms: float = 4000,
    scroll_steps: int = 6,
    capture_text: bool = False,
) -> list[str]:
    behaviour = rng or random.Random()
    errors = cast(list[str], rec.setdefault("errors", []))
    for attempt in (1, 2):
        rec["attempts"] = attempt
        page = ctx.new_page()
        try:
            page.set_default_timeout(20_000)
            resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            _settle_page(page, settle_ms)
            _humanise(page, behaviour)
            _scroll_to_stable(page, scroll_steps)
            rec.update(
                {
                    "status": getattr(resp, "status", None),
                    "title": page.title(),
                    "emails": sorted(page_emails(page)),
                    "final_url": page.url,
                }
            )
            if capture_text:
                with suppress(Exception):
                    rec["text"] = page.inner_text("body")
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
            if capture_dir is not None:
                _capture(page, capture_dir, url)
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
