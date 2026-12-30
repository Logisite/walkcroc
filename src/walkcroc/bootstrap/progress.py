"""Cycle progress: checkpoints, state.json and result rotation."""

from __future__ import annotations

import json
import logging
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

from walkcroc.kernel.context import SliceContext
from walkcroc.kernel.scheduling import reorganise

log = logging.getLogger(__name__)

REORG_INTERVAL_S = 900.0
_LAST_REORG_AT: list[float] = [0.0]


def rotate_results(out_dir: Path) -> None:
    for name in ("http_results.jsonl", "browser_results.jsonl", "deep_results.jsonl"):
        path = out_dir / name
        with suppress(OSError):
            if path.exists() and path.stat().st_size > 50_000_000:
                path.replace(path.with_suffix(".jsonl.1"))


def checkpoint(ctx: SliceContext) -> None:
    maybe_reorganise(ctx, set(ctx.seeds))
    ctx.frontier.checkpoint()
    ctx.graph.checkpoint()
    rotate_results(ctx.out_dir)
    path = ctx.out_dir / "state.json"
    merged: dict[str, Any] = {}
    with suppress(Exception):
        existing = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(existing, dict):
            merged = dict(existing.get("metrics") or {})
    for key, value in ctx.metrics.items():
        if key.startswith("spec:") or key not in merged:
            merged[key] = value
        elif isinstance(value, dict) and isinstance(merged.get(key), dict):
            combined = dict(merged[key])
            for field, numbers in value.items():
                if isinstance(numbers, (int, float)):
                    combined[field] = max(combined.get(field, 0), numbers)
                else:
                    combined[field] = numbers
            merged[key] = combined
        else:
            merged[key] = value
    state = {
        "updated_at": time.time(),
        "stats": ctx.frontier.stats(),
        "graph": ctx.graph.stats(),
        "metrics": merged,
    }
    tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(state, default=str), encoding="utf-8")
    tmp.replace(path)
    with suppress(OSError):
        (ctx.out_dir / "heartbeat").write_text(str(time.time()), encoding="utf-8")


def maybe_reorganise(
    ctx: SliceContext, seeds: set[str], force: bool = False
) -> dict[str, Any] | None:
    if not getattr(ctx.config, "reorganise_each_cycle", False):
        return None
    now = time.monotonic()
    if not force and now - _LAST_REORG_AT[0] < REORG_INTERVAL_S:
        return None
    _LAST_REORG_AT[0] = now
    normalised = {s.lower().removeprefix("www.").rstrip("/") for s in seeds if s}
    normalised |= {
        d.lower().removeprefix("www.").rstrip("/")
        for d in ctx.frontier.all_domains()
        if d
    }
    if not normalised:
        return None
    try:
        return reorganise(ctx.graph, normalised, ctx.out_dir)
    except Exception:
        log.exception("reorganise failed")
        return None
