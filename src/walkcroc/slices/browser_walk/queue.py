"""Browser queue selection: asset and dead filtering, dedupe, merge."""

from __future__ import annotations

import json
from typing import Any, cast

from walkcroc.kernel.scheduling import is_asset_url

_DEAD_REASONS = ("fetch_failed:404", "fetch_failed:401", "fetch_failed:406")


def _parse(line: str) -> dict[str, Any] | None:
    try:
        loaded: object = json.loads(line)
    except Exception:
        return None
    return cast("dict[str, Any]", loaded) if isinstance(loaded, dict) else None


def select_targets(
    lines: list[str], max_pages: int
) -> tuple[list[dict[str, Any]], list[str], int, int]:
    targets: list[dict[str, Any]] = []
    remaining: list[str] = []
    skipped_assets = 0
    skipped_dead = 0
    seen_urls: set[str] = set()
    for line in lines:
        t = _parse(line)
        if t is None:
            remaining.append(line)
            continue
        url = str(t.get("url", ""))
        if is_asset_url(url):
            skipped_assets += 1
            continue
        if any(str(t.get("reason", "")).startswith(p) for p in _DEAD_REASONS):
            skipped_dead += 1
            continue
        if url in seen_urls:
            continue
        seen_urls.add(url)
        if len(targets) < max_pages:
            targets.append(t)
        else:
            remaining.append(line)
    return targets, remaining, skipped_assets, skipped_dead


def merge_queue(current_lines: list[str], processed_urls: set[str]) -> list[str]:
    final: list[str] = []
    for line in current_lines:
        if not line.strip():
            continue
        t = _parse(line)
        if t is None or str(t.get("url", "")) not in processed_urls:
            final.append(line)
    return final


def prune_queue(lines: list[str]) -> list[str]:
    """Drop rows that can never be fetched: assets and dead 4xx."""
    kept: list[str] = []
    for line in lines:
        t = _parse(line)
        if t is None:
            kept.append(line)
            continue
        if is_asset_url(str(t.get("url", ""))):
            continue
        if any(str(t.get("reason", "")).startswith(p) for p in _DEAD_REASONS):
            continue
        kept.append(line)
    return kept
