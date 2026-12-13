"""HN intel slice: comment deposits by domain via the Algolia API."""

from __future__ import annotations

import re
import urllib.parse
from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _search(base_url: str, query: str) -> list[dict[str, Any]]:
    if urllib.parse.urlparse(base_url).scheme not in ("http", "https"):
        msg = f"refusing non-http HN endpoint: {base_url}"
        raise ValueError(msg)
    with httpx.Client(timeout=25) as client:
        resp = client.get(
            base_url + "/search_by_date",
            params={"query": query, "tags": "comment", "hitsPerPage": "40"},
            headers={"User-Agent": "Mozilla/5.0 (lead-research)"},
        )
        resp.raise_for_status()
        data = cast(dict[str, Any], resp.json())
        return cast(list[dict[str, Any]], data.get("hits", []))


def _deposit_hits(
    ctx: SliceContext, result: SliceResult, hits: list[dict[str, Any]]
) -> None:
    for h in hits:
        author = h.get("author") or "unknown"
        body = re.sub(
            r"<[^>]+>",
            " ",
            (h.get("comment_text") or "") + " " + (h.get("story_text") or ""),
        )
        src = f"https://news.ycombinator.com/item?id={h.get('objectID', '')}"
        if ctx.graph.node_id("account", f"hn:{author}") is None:
            ctx.graph.upsert_node("account", f"hn:{author}", {"platform": "hackernews"})
        for em in sorted(set(_EMAIL_RE.findall(body))):
            if ctx.deposit_email(em, src, person=f"hn:{author}", person_kind="account"):
                result.emails += 1
            else:
                result.skipped += 1


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    for domain in sorted(ctx.seeds):
        if ctx.stop.is_set():
            break
        query = f"@{domain}"
        src_url = f"{ctx.config.hn_base_url}/search_by_date?query={query}"
        try:
            hits = _search(ctx.config.hn_base_url, query)
        except Exception as e:
            result.errors += 1
            ctx.log_failure("hn", src_url, f"{type(e).__name__}: {e}", domain=domain)
            continue
        _deposit_hits(ctx, result, hits)
    return result
