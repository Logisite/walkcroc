"""Work pieces per slice family: the quanta a spec expands into."""

from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import suppress
from typing import Any, cast

from walkcroc.daemon.specs import Spec
from walkcroc.kernel.context import SliceContext, SliceResult


def queue_domain(line: str) -> str:
    with suppress(Exception):
        loaded: object = json.loads(line)
        if isinstance(loaded, dict):
            found = cast(dict[str, object], loaded).get("domain")
            return found if isinstance(found, str) else ""
    return ""


def selector_domains(ctx: SliceContext, selector: str) -> list[str]:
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
            queue_domain_name = queue_domain(line)
            if queue_domain_name:
                found.append(queue_domain_name)
        return found
    return []


def spec_domains(ctx: SliceContext, spec: Spec) -> list[str]:
    combined = list(spec.domains)
    for selector in spec.selectors:
        combined.extend(selector_domains(ctx, selector))
    return list(dict.fromkeys(combined))


def whole(
    ctx: SliceContext, fn: Callable[[SliceContext], SliceResult], domains: list[str]
) -> SliceResult:
    saved = set(ctx.seeds)
    ctx.seeds = set(domains)
    try:
        return fn(ctx)
    finally:
        ctx.seeds = saved


def deepen(ctx: SliceContext, session: object, domain: str) -> SliceResult:
    from walkcroc.slices.http_walk.quanta import HttpSession, run_deepen_domain

    ctx.frontier.reopen_domain(domain)
    return run_deepen_domain(ctx, cast(HttpSession, session), domain)


def http_pieces(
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
            ("http", (lambda d=domain: deepen(ctx, session, d)))
            for domain in domains
            if domain in yielding
        )
    return pieces


def intel_pieces(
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
    if beh.get("intel_stage"):
        from walkcroc.slices.stage_intel import quanta as stage_quanta

        pieces.extend(islice(stage_quanta(ctx, capped or None), cap))
    if beh.get("intel_ats"):
        from walkcroc.slices.ats_intel import quanta as ats_quanta

        pieces.extend(islice(ats_quanta(ctx, capped or None), cap))
    if beh.get("intel_rerank"):
        from walkcroc.slices.rerank_intel import quanta as rerank_quanta

        pieces.extend(islice(rerank_quanta(ctx, capped or None), cap))
    if beh.get("intel_hn"):
        pieces.append(("hn", lambda: whole(ctx, hn_collect, capped)))
    if beh.get("graphwalk"):
        pieces.append(("graphwalk", lambda: whole(ctx, graphwalk_collect, capped)))
    if beh.get("intel_seeds"):
        from walkcroc.slices.seed_discovery import quanta as seeds_quanta

        pieces.extend(seeds_quanta(ctx))
    return pieces


def browser_clone_pieces(
    ctx: SliceContext, spec: Spec, domains: list[str]
) -> list[tuple[str, Any]]:
    from walkcroc.slices.browser_walk import quanta as browser_quanta
    from walkcroc.slices.clone_mine import quanta as clone_quanta

    beh = spec.behaviours
    pieces: list[tuple[str, Any]] = []
    if beh.get("browser") and not getattr(ctx.config, "browser_drainer", False):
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
