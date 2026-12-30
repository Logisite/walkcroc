"""Spec reconciliation: caps, work pieces and completion status."""

from __future__ import annotations

from typing import Any

from walkcroc.bootstrap.pieces import (
    browser_clone_pieces,
    http_pieces,
    intel_pieces,
    spec_domains,
)
from walkcroc.bootstrap.progress import checkpoint
from walkcroc.bootstrap.runner import run_one_quantum
from walkcroc.daemon.specs import Spec
from walkcroc.kernel.context import SliceContext


def apply_caps(ctx: SliceContext, spec: Spec) -> dict[str, Any]:
    saved: dict[str, Any] = {}
    for key, value in spec.caps.items():
        if key == "max_domains_per_iteration":
            continue
        attr = "seed_discovery_sources" if key == "seed_sources" else key
        saved[attr] = getattr(ctx.config, attr, None)
        setattr(ctx.config, attr, value)
    return saved


def restore_caps(ctx: SliceContext, saved: dict[str, Any]) -> None:
    for key, value in saved.items():
        setattr(ctx.config, key, value)


def spec_quanta(
    ctx: SliceContext, spec: Spec, domains: list[str]
) -> list[tuple[str, Any]]:
    pieces: list[tuple[str, Any]] = []
    pieces.extend(browser_clone_pieces(ctx, spec, domains))
    if spec.behaviours.get("intel_seeds"):
        from walkcroc.slices.seed_discovery import quanta as seeds_quanta

        pieces.extend(seeds_quanta(ctx))
    if spec.behaviours.get("http"):
        pieces.extend(http_pieces(ctx, spec, domains))
    rest = intel_pieces(ctx, spec, domains)
    pieces.extend(p for p in rest if not p[0].startswith("seeds:"))
    return pieces


def completion_status(spec: Spec, slot: dict[str, Any], remaining: list[str]) -> str:
    if spec.completion.startswith("until_emails:"):
        try:
            target = int(spec.completion.split(":", 1)[1])
        except ValueError:
            return "converging"
        return "satisfied" if int(slot.get("emails", 0)) >= target else "converging"
    if spec.completion == "exhausted":
        return "satisfied" if not remaining else "converging"
    return "converging"


def run_specs(ctx: SliceContext, stats: dict[str, Any], specs: list[Spec]) -> None:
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
        domains = spec_domains(ctx, spec)
        saved = apply_caps(ctx, spec)
        try:
            pieces = spec_quanta(ctx, spec, domains)
            for slice_name, fn in pieces:
                if ctx.stop.is_set():
                    break
                slot["status"] = "converging"
                run_one_quantum(ctx, stats, slice_name, fn, spec, slot)
                checkpoint(ctx)
            remaining = [
                d
                for d in domains
                if ctx.frontier.domain_status(d) in ("pending", "partial")
            ]
            if not pieces or spec.completion != "continuous":
                slot["status"] = completion_status(spec, slot, remaining)
        finally:
            restore_caps(ctx, saved)
        checkpoint(ctx)
