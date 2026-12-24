"""Cycle progress: checkpoints, state.json and result rotation."""

from __future__ import annotations

import json
import time
from contextlib import suppress
from pathlib import Path

from walkcroc.kernel.context import SliceContext
from walkcroc.kernel.scheduling import reorganise


def rotate_results(out_dir: Path) -> None:
    for name in ("http_results.jsonl", "browser_results.jsonl", "deep_results.jsonl"):
        path = out_dir / name
        with suppress(OSError):
            if path.exists() and path.stat().st_size > 50_000_000:
                path.replace(path.with_suffix(".jsonl.1"))


def checkpoint(ctx: SliceContext) -> None:
    ctx.frontier.checkpoint()
    ctx.graph.checkpoint()
    rotate_results(ctx.out_dir)
    state = {
        "updated_at": time.time(),
        "stats": ctx.frontier.stats(),
        "graph": ctx.graph.stats(),
        "metrics": ctx.metrics,
    }
    path = ctx.out_dir / "state.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, default=str), encoding="utf-8")
    tmp.replace(path)
    with suppress(OSError):
        (ctx.out_dir / "heartbeat").write_text(str(time.time()), encoding="utf-8")


def maybe_reorganise(ctx: SliceContext, seeds: set[str]) -> None:
    if not getattr(ctx.config, "reorganise_each_cycle", False):
        return
    normalised = {s.lower().removeprefix("www.").rstrip("/") for s in seeds if s}
    normalised |= {
        d.lower().removeprefix("www.").rstrip("/")
        for d in ctx.frontier.all_domains()
        if d
    }
    if not normalised:
        return
    with suppress(Exception):
        reorganise(ctx.graph, normalised, ctx.out_dir)
