"""Composition root: builds ctx from config, runs enabled slices."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

from walkcroc.daemon.specs import Spec
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import BrowserFleetPort, SliceContext, SliceResult
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.scheduling import reorganise
from walkcroc.slices.registry import SLICES, SliceEntry, enabled_slices, run_slices


def build_context(
    out_dir: Path,
    seeds: set[str] | list[str],
    config: CrawlConfig | None = None,
    deep_domains: list[str] | None = None,
    stop: threading.Event | None = None,
    browser_fleet: BrowserFleetPort | None = None,
) -> SliceContext:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg = config or CrawlConfig(out_dir=out_dir)
    seed_set = {str(s).lower().removeprefix("www.") for s in seeds}
    frontier = Frontier(out_dir / "frontier.db")
    frontier.register_domains(sorted(seed_set))
    return SliceContext(
        graph=GraphDB(out_dir / "graph.db"),
        frontier=frontier,
        seeds=seed_set,
        config=cfg,
        out_dir=out_dir,
        deep_domains=list(deep_domains or []),
        stop=stop if stop is not None else threading.Event(),
        browser_fleet=browser_fleet,
    )


_QUANTUM_DEADLINES = {"http": 180.0, "browser": 180.0, "clone": 330.0}


def _rotate_results(out_dir: Path) -> None:
    for name in ("http_results.jsonl", "browser_results.jsonl", "deep_results.jsonl"):
        path = out_dir / name
        with suppress(OSError):
            if path.exists() and path.stat().st_size > 50_000_000:
                path.replace(path.with_suffix(".jsonl.1"))


def checkpoint(ctx: SliceContext) -> None:
    ctx.frontier.checkpoint()
    ctx.graph.checkpoint()
    _rotate_results(ctx.out_dir)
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


def _maybe_reorganise(ctx: SliceContext, seeds: set[str]) -> None:
    if not getattr(ctx.config, "reorganise_each_cycle", False):
        return
    normalised = {s.lower().removeprefix("www.").rstrip("/") for s in seeds if s}
    if not normalised:
        return
    with suppress(Exception):
        reorganise(ctx.graph, normalised, ctx.out_dir)


def _slice_dict(result: SliceResult) -> dict[str, int]:
    return {
        "pages": result.pages,
        "emails": result.emails,
        "errors": result.errors,
        "skipped": result.skipped,
    }


def _accumulate(stats: dict[str, Any], name: str, result: SliceResult) -> None:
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
        stats[name] = _slice_dict(result)


def _run_slice_quanta(
    ctx: SliceContext, stats: dict[str, Any], name: str, entry: SliceEntry
) -> None:
    if entry.quanta is None:
        result = run_slices(ctx, [name]).get(name, SliceResult(errors=1))
        _accumulate(stats, name, result)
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
            started = time.monotonic()
            failed = False
            try:
                result = fn()
            except Exception as e:
                failed = True
                ctx.log_failure(name, "", f"quantum failed: {type(e).__name__}: {e}")
                result = SliceResult(errors=1)
            duration = round(time.monotonic() - started, 3)
            slot = ctx.metrics.setdefault(
                name,
                {
                    "quanta_done": 0,
                    "quanta_failed": 0,
                    "last_duration_s": 0.0,
                    "last_error": "",
                },
            )
            slot["last_duration_s"] = duration
            if failed:
                slot["quanta_failed"] = int(slot.get("quanta_failed", 0)) + 1
                slot["last_error"] = "quantum failed"
            else:
                slot["quanta_done"] = int(slot.get("quanta_done", 0)) + 1
            deadline = _QUANTUM_DEADLINES.get(name, 120.0)
            if duration > deadline:
                slow_entry = {
                    "ts": time.time(),
                    "event": "quantum.slow",
                    "slice": name,
                    "duration_s": duration,
                }
                with (
                    suppress(OSError),
                    (ctx.out_dir / "events.jsonl").open("a", encoding="utf-8") as fh,
                ):
                    fh.write(json.dumps(slow_entry) + "\n")
            _accumulate(stats, name, result)
            checkpoint(ctx)
    except Exception as e:
        ctx.log_failure(name, "", f"quanta failed: {type(e).__name__}: {e}")
        checkpoint(ctx)


def _selector_domains(ctx: SliceContext, selector: str) -> list[str]:
    if selector in ("pending", "partial"):
        return [
            d
            for d in ctx.frontier.pending_domains(limit=100_000)
            if ctx.frontier.domain_status(d) == selector
        ]
    if selector == "yielding":
        return ctx.frontier.yielding_domains(limit=100_000)
    if selector == "browser_queue":
        found: list[str] = []
        for line in ctx.frontier.read_browser_queue():
            queue_domain = _queue_domain(line)
            if queue_domain:
                found.append(queue_domain)
        return found
    return []


def _spec_domains(ctx: SliceContext, spec: Spec) -> list[str]:
    combined = list(spec.domains)
    for selector in spec.selectors:
        combined.extend(_selector_domains(ctx, selector))
    return list(dict.fromkeys(combined))


def _queue_domain(line: str) -> str:
    with suppress(Exception):
        loaded: object = json.loads(line)
        if isinstance(loaded, dict):
            found = cast(dict[str, object], loaded).get("domain")
            return found if isinstance(found, str) else ""
    return ""


def _apply_caps(ctx: SliceContext, spec: Spec) -> dict[str, Any]:
    saved: dict[str, Any] = {}
    for key, value in spec.caps.items():
        if key == "max_domains_per_iteration":
            continue
        saved[key] = getattr(ctx.config, key, None)
        setattr(ctx.config, key, value)
    return saved


def _restore_caps(ctx: SliceContext, saved: dict[str, Any]) -> None:
    for key, value in saved.items():
        setattr(ctx.config, key, value)


def _intel_pieces(
    ctx: SliceContext, spec: Spec, domains: list[str]
) -> list[tuple[str, Any]]:
    from itertools import islice

    from walkcroc.slices.dns_intel import quanta as dns_quanta
    from walkcroc.slices.graphwalk import collect as graphwalk_collect
    from walkcroc.slices.hn_intel import collect as hn_collect
    from walkcroc.slices.registries import quanta as registries_quanta

    beh = spec.behaviours
    cap = int(spec.caps.get("max_domains_per_iteration") or 20)
    capped = domains[:cap]
    pieces: list[tuple[str, Any]] = []
    if beh.get("intel_dns"):
        pieces.extend(islice(dns_quanta(ctx, capped or None), cap))
    if beh.get("intel_registries"):
        pieces.extend(islice(registries_quanta(ctx, capped or None), cap))
    if beh.get("intel_hn"):
        pieces.append(("hn", lambda: _whole(ctx, hn_collect, capped)))
    if beh.get("graphwalk"):
        pieces.append(("graphwalk", lambda: _whole(ctx, graphwalk_collect, capped)))
    return pieces


def _http_pieces(
    ctx: SliceContext, spec: Spec, domains: list[str]
) -> list[tuple[str, Any]]:
    from walkcroc.slices.http_walk.quanta import open_session, run_one_domain

    session = open_session(ctx)
    cap = int(spec.caps.get("max_domains_per_iteration") or 20)
    live_domains = [d for d in domains if not ctx.frontier.is_done(d)]
    pieces: list[tuple[str, Any]] = [
        ("http", (lambda d=domain: run_one_domain(ctx, session, d, deepen=False)))
        for domain in live_domains[:cap]
    ]
    if spec.kind == "exhaust":
        yielding = set(ctx.frontier.yielding_domains(limit=100_000))
        pieces.extend(
            ("http", (lambda d=domain: _deepen(ctx, session, d)))
            for domain in domains
            if domain in yielding
        )
    return pieces


def _browser_clone_pieces(
    ctx: SliceContext, spec: Spec, domains: list[str]
) -> list[tuple[str, Any]]:
    from walkcroc.slices.browser_walk import quanta as browser_quanta
    from walkcroc.slices.clone_mine import quanta as clone_quanta

    beh = spec.behaviours
    pieces: list[tuple[str, Any]] = []
    if beh.get("browser"):
        pieces.extend(browser_quanta(ctx, domains or None))
    if beh.get("clone"):
        orgs_raw = spec.caps.get("clone_orgs")
        orgs = (
            [o for o in cast(list[object], orgs_raw) if isinstance(o, str)]
            if isinstance(orgs_raw, list)
            else None
        )
        pieces.extend(clone_quanta(ctx, orgs))
    return pieces


def _spec_quanta(
    ctx: SliceContext, spec: Spec, domains: list[str]
) -> list[tuple[str, Any]]:
    pieces: list[tuple[str, Any]] = []
    if spec.behaviours.get("http"):
        pieces.extend(_http_pieces(ctx, spec, domains))
    pieces.extend(_intel_pieces(ctx, spec, domains))
    pieces.extend(_browser_clone_pieces(ctx, spec, domains))
    return pieces


def _deepen(ctx: SliceContext, session: object, domain: str) -> SliceResult:
    from walkcroc.slices.http_walk.quanta import run_deepen_domain

    ctx.frontier.reopen_domain(domain)
    return run_deepen_domain(ctx, session, domain)  # type: ignore[arg-type]


def _whole(
    ctx: SliceContext,
    fn: Callable[[SliceContext], SliceResult],
    domains: list[str],
) -> SliceResult:
    saved = set(ctx.seeds)
    ctx.seeds = set(domains)
    try:
        return fn(ctx)
    finally:
        ctx.seeds = saved


def _run_specs(ctx: SliceContext, stats: dict[str, Any], specs: list[Spec]) -> None:
    for spec in specs:
        if ctx.stop.is_set():
            break
        slot = ctx.metrics.setdefault(
            f"spec:{spec.name}",
            {
                "quanta_done": 0,
                "quanta_failed": 0,
                "emails": 0,
                "status": "converging",
                "last_error": "",
            },
        )
        if not spec.enabled:
            slot["status"] = "paused"
            checkpoint(ctx)
            continue
        domains = _spec_domains(ctx, spec)
        saved = _apply_caps(ctx, spec)
        try:
            pieces = _spec_quanta(ctx, spec, domains)
            for slice_name, fn in pieces:
                if ctx.stop.is_set():
                    break
                slot["status"] = "converging"
                _run_one_quantum(ctx, stats, slice_name, fn, spec, slot)
                checkpoint(ctx)
            _maybe_reorganise(ctx, set(domains) | set(ctx.seeds))
            remaining = [
                d
                for d in domains
                if ctx.frontier.domain_status(d) in ("pending", "partial")
            ]
            if not pieces or spec.completion != "continuous":
                slot["status"] = _completion_status(spec, slot, remaining)
        finally:
            _restore_caps(ctx, saved)
        checkpoint(ctx)


def _completion_status(spec: Spec, slot: dict[str, Any], remaining: list[str]) -> str:
    if spec.completion.startswith("until_emails:"):
        try:
            target = int(spec.completion.split(":", 1)[1])
        except ValueError:
            return "converging"
        return "satisfied" if int(slot.get("emails", 0)) >= target else "converging"
    if spec.completion == "exhausted":
        return "satisfied" if not remaining else "converging"
    return "converging"


def _run_one_quantum(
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
    deadline = _QUANTUM_DEADLINES.get(name, 120.0)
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
    _accumulate(stats, name, result)


def run_cycle(
    out_dir: Path,
    seeds: set[str] | list[str],
    config: CrawlConfig | None = None,
    names: list[str] | None = None,
    deep_domains: list[str] | None = None,
    stop: threading.Event | None = None,
    browser_fleet: BrowserFleetPort | None = None,
    specs: list[Spec] | None = None,
) -> dict[str, Any]:
    ctx = build_context(
        out_dir, seeds, config, deep_domains, stop=stop, browser_fleet=browser_fleet
    )
    stats: dict[str, Any] = {"emails": 0, "pages": 0, "domains": len(ctx.seeds)}
    try:
        if specs is not None:
            _run_specs(ctx, stats, specs)
            stats["graph"] = ctx.graph.stats()
            stats["frontier"] = ctx.frontier.stats()
            return stats
        wanted = names if names is not None else enabled_slices(ctx.config)
        for name in wanted:
            if ctx.stop.is_set():
                break
            entry = SLICES.get(name)
            if entry is None:
                continue
            _run_slice_quanta(ctx, stats, name, entry)
        _maybe_reorganise(ctx, set(ctx.seeds))
        checkpoint(ctx)
        stats["graph"] = ctx.graph.stats()
        stats["frontier"] = ctx.frontier.stats()
        return stats
    finally:
        ctx.close()
