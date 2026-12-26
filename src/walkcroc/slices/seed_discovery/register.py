"""Shared seed registration: policy, frontier dedupe, provenance and stats."""

from __future__ import annotations

import json
import time
from collections.abc import Iterable
from typing import Any, cast
from urllib.parse import urlparse

from walkcroc.kernel.context import SliceContext
from walkcroc.kernel.scheduling.domains import is_denylisted, registrable_domain

_HOSTED_DENYLIST = (
    "github.io",
    "pages.dev",
    "vercel.app",
    "netlify.app",
    "amplifyapp.com",
    "replit.dev",
    "glitch.me",
    "herokuapp.com",
    "firebaseapp.com",
    "buymeacoffee.com",
    "youtu.be",
)


def _host(url: str) -> str:
    parsed = urlparse(url if "://" in url else "https://" + url)
    return (parsed.hostname or "").lower()


def _candidate_domain(url: str) -> str:
    host = _host(url)
    if not host or "." not in host:
        return ""
    return registrable_domain(host)


def _stats(ctx: SliceContext, via: str) -> dict[str, Any]:
    sources = ctx.metrics.setdefault("seed_sources", {})
    entry = sources.setdefault(
        via,
        {
            "considered": 0,
            "accepted": 0,
            "rejected": {
                "denylisted": 0,
                "known": 0,
                "hosted": 0,
                "invalid": 0,
                "validation_failed": 0,
                "cap": 0,
            },
            "errors": 0,
            "duration_s": 0.0,
            "last_error": "",
        },
    )
    return cast(dict[str, Any], entry)


def _reject(stats: dict[str, Any], reason: str) -> None:
    rejected = stats["rejected"]
    rejected[reason] = int(rejected.get(reason, 0)) + 1


def _emit(
    ctx: SliceContext,
    via: str,
    source_url: str,
    domain: str,
    source_domain: str,
    stats: dict[str, Any],
) -> None:
    entry = {
        "ts": time.time(),
        "event": "seed.discovered",
        "domain": domain,
        "via": via,
        "source": source_url,
        "source_domain": source_domain,
        "considered": stats["considered"],
        "accepted": stats["accepted"],
        "rejected": dict(stats["rejected"]),
    }
    with (ctx.out_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
        fh.flush()


def register_candidates(
    ctx: SliceContext,
    urls: Iterable[str],
    via: str,
    source_url: str,
    denylist: Iterable[str] | None = None,
    max_total: int = 200,
    validate: bool = False,
) -> int:
    """Register new candidate domains through one policy path.

    Returns the number of newly registered domains. Never raises to the
    caller: one bad candidate cannot stop a source or a cycle.
    """
    cfg = ctx.config
    stats = _stats(ctx, via)
    started = time.monotonic()
    blocked = list(cfg.link_seed_denylist) + list(_HOSTED_DENYLIST)
    if denylist:
        blocked.extend(denylist)
    for raw in urls:
        stats["considered"] += 1
        if stats["accepted"] >= max_total:
            _reject(stats, "cap")
            break
        domain = _candidate_domain(raw)
        host = _host(raw)
        if not domain:
            _reject(stats, "invalid")
            continue
        if is_denylisted(domain, host, blocked):
            _reject(stats, "denylisted")
            continue
        if ctx.frontier.known_domain(domain):
            _reject(stats, "known")
            continue
        if validate:
            from walkcroc.kernel.fetch import Fetcher

            res = Fetcher(cfg).fetch(f"https://{domain}/")
            if not res.ok:
                _reject(stats, "validation_failed")
                continue
        if ctx.frontier.register_domains([domain]) == 0:
            _reject(stats, "known")
            continue
        ctx.graph.add_edge(
            "domain", via, "discovered_via", "domain", domain, source_url
        )
        stats["accepted"] += 1
        _emit(ctx, via, source_url, domain, raw, stats)
    stats["duration_s"] = round(time.monotonic() - started, 3)
    return int(stats["accepted"])
