"""GitHub driven adapter: seed domains from recent repositories' homepages."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.seed_discovery.register import register_candidates


def github_repo_homes(ctx: SliceContext, result: SliceResult) -> list[str]:
    """Fetch homepages from the most recently created public repositories."""
    cfg = ctx.config
    base = str(getattr(cfg, "github_api_url", "https://api.github.com")).rstrip("/")
    if not base.startswith(("http://", "https://")):
        msg = f"refusing non-http GitHub endpoint: {base}"
        raise ValueError(msg)
    days = max(1, int(getattr(cfg, "github_created_days", 1)))
    since = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%d")
    win_from = str(getattr(cfg, "seeds_window_from", "") or "")
    win_to = str(getattr(cfg, "seeds_window_to", "") or "")
    created_q = (
        f"created:{win_from}..{win_to}" if win_from and win_to else f"created:>{since}"
    )
    pages = max(1, int(getattr(cfg, "github_max_pages_per_cycle", 3)))
    token = getattr(cfg, "github_token", "") or ""
    headers = {"User-Agent": "Mozilla/5.0 (lead-research)"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    homes: list[str] = []
    with httpx.Client(timeout=25, headers=headers) as client:
        for page in range(1, pages + 1):
            if ctx.stop.is_set():
                break
            try:
                resp = client.get(
                    f"{base}/search/repositories",
                    params={
                        "q": created_q,
                        "sort": "created",
                        "order": "desc",
                        "per_page": 100,
                        "page": page,
                    },
                )
                resp.raise_for_status()
                data = cast(dict[str, Any], resp.json())
            except Exception as e:
                result.errors += 1
                ctx.log_failure(
                    "seeds:github_repos",
                    f"{base}/search/repositories",
                    f"{type(e).__name__}: {e}",
                )
                break
            items = cast(list[dict[str, Any]], data.get("items") or [])
            for item in items:
                owner = item.get("owner") or {}
                if (
                    getattr(cfg, "github_org_owners_only", True)
                    and owner.get("type") != "Organization"
                ):
                    continue
                home = item.get("homepage")
                if not isinstance(home, str) or not home.strip():
                    continue
                from urllib.parse import urlparse

                from walkcroc.kernel.scheduling.domains import (
                    is_denylisted,
                    registrable_domain,
                )
                from walkcroc.slices.seed_discovery.register import _HOSTED_DENYLIST

                parsed = urlparse(home if "://" in home else "https://" + home.strip())
                host = (parsed.hostname or "").lower()
                if not host or "." not in host:
                    continue
                blocked = list(_HOSTED_DENYLIST) + list(cfg.link_seed_denylist)
                if is_denylisted(registrable_domain(host), host, blocked):
                    continue
                homes.append(home.strip())
            if len(items) < 100:
                break
    return homes


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    homes = github_repo_homes(ctx, result)
    registered = register_candidates(
        ctx,
        homes,
        via="github_repos",
        source_url=str(getattr(ctx.config, "github_api_url", "https://api.github.com"))
        + "/search/repositories",
        max_total=int(getattr(ctx.config, "seeds_max_per_source_per_cycle", 100)),
    )
    result.pages += len(homes)
    result.emails += registered
    return result
