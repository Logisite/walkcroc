"""Quantum execution and per-lane metric accumulation."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from walkcroc.bootstrap.progress import checkpoint
from walkcroc.daemon.specs import Spec
from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.registry import SliceEntry, run_slices

DEADLINES = {"http": 180.0, "browser": 180.0, "clone": 330.0}


def slice_dict(result: SliceResult) -> dict[str, int]:
    return {
        "pages": result.pages,
        "emails": result.emails,
        "errors": result.errors,
        "skipped": result.skipped,
    }


def accumulate(stats: dict[str, Any], name: str, result: SliceResult) -> None:
    stats["pages"] = int(stats.get("pages", 0)) + result.pages
    stats["emails"] = int(stats.get("emails", 0)) + result.emails
    if name == "browser":
        stats["browser"] = {
            "queued": result.skipped,
            "rendered": result.pages,
            "emails": result.emails,
            "errors": result.errors,
        }
    elif name == "clone":
        stats["clone_lane"] = {
            "commit_emails": 0,
            "header_emails": 0,
            "emails": result.emails,
            "errors": result.errors,
            "skipped": result.skipped,
        }
    elif name == "http":
        pass  # main crawl folds into the top-level totals
    else:
        stats[name] = slice_dict(result)


def run_one_quantum(
    ctx: SliceContext,
    stats: dict[str, Any],
    name: str,
    fn: Callable[[], SliceResult],
    spec: Spec | None = None,
    slot: dict[str, Any] | None = None,
) -> None:
    with suppress(OSError):
        (ctx.out_dir / "heartbeat").write_text(str(time.time()), encoding="utf-8")
    started = time.monotonic()
    failed = False
    try:
        result = fn()
    except Exception as e:
        failed = True
        ctx.log_failure(name, "", f"quantum failed: {type(e).__name__}: {e}")
        result = SliceResult(errors=1)
    duration = round(time.monotonic() - started, 3)
    slice_slot = ctx.metrics.setdefault(
        name,
        {
            "quanta_done": 0,
            "quanta_failed": 0,
            "last_duration_s": 0.0,
            "last_error": "",
        },
    )
    slice_slot["last_duration_s"] = duration
    if failed:
        slice_slot["quanta_failed"] = int(slice_slot.get("quanta_failed", 0)) + 1
        slice_slot["last_error"] = "quantum failed"
        if slot is not None:
            slot["quanta_failed"] = int(slot.get("quanta_failed", 0)) + 1
            slot["last_error"] = "quantum failed"
    else:
        slice_slot["quanta_done"] = int(slice_slot.get("quanta_done", 0)) + 1
        if slot is not None:
            slot["quanta_done"] = int(slot.get("quanta_done", 0)) + 1
            slot["emails"] = int(slot.get("emails", 0)) + result.emails
    deadline = DEADLINES.get(name, 120.0)
    if duration > deadline:
        slow = {
            "ts": time.time(),
            "event": "quantum.slow",
            "slice": name,
            "spec": spec.name if spec else "",
            "duration_s": duration,
        }
        with (
            suppress(OSError),
            (ctx.out_dir / "events.jsonl").open("a", encoding="utf-8") as fh,
        ):
            fh.write(json.dumps(slow) + "\n")
    accumulate(stats, name, result)


def run_slice_quanta(
    ctx: SliceContext, stats: dict[str, Any], name: str, entry: SliceEntry
) -> None:
    if entry.quanta is None:
        result = run_slices(ctx, [name]).get(name, SliceResult(errors=1))
        accumulate(stats, name, result)
        checkpoint(ctx)
        return
    try:
        for _qname, fn in entry.quanta(ctx):
            if ctx.stop.is_set():
                break
            with suppress(OSError):
                (ctx.out_dir / "heartbeat").write_text(
                    str(time.time()), encoding="utf-8"
                )
            run_one_quantum(ctx, stats, name, fn)
            checkpoint(ctx)
    except Exception as e:
        ctx.log_failure(name, "", f"quanta failed: {type(e).__name__}: {e}")
        checkpoint(ctx)
