"""API payload builders kept free of FastAPI wiring."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from walkcroc.daemon.specs import parse_spec_text
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB

if TYPE_CHECKING:
    from walkcroc.daemon.api.live import DaemonState
    from walkcroc.daemon.specs import Spec


class HealthOut(BaseModel):
    status: str
    service: str
    phase: str
    config_version: int
    restart_required: list[str]
    version: str
    pid: int
    uptime: float


class PlanRequest(BaseModel):
    spec: str


class ScrapeRequest(BaseModel):
    url: str


def emails_payload(
    state: DaemonState, domain: str, limit: int, offset: int
) -> dict[str, Any]:
    graph = state.graph or GraphDB(state.out_dir / "graph.db")
    if domain:
        prov = {str(row["email"]): row["found_on"] for row in graph.export_emails()}
        base = graph.emails_for_domain(domain)
        rows: list[dict[str, Any]] = [
            {**r, "found_on": prov.get(str(r.get("email", "")), [])} for r in base
        ]
    else:
        rows = graph.export_emails()
    return {
        "domain": domain,
        "total": len(rows),
        "emails": rows[offset : offset + limit],
    }


def tree_payload(state: DaemonState, domain: str) -> dict[str, Any]:
    frontier = state.frontier or Frontier(state.out_dir / "frontier.db")
    queued = frontier.queued_urls(domain) if domain else []
    status = frontier.domain_status(domain) if domain else None
    return {
        "domain": domain,
        "status": status,
        "total_queued": len(queued),
        "queued": [
            {"url": url, "priority": pri, "depth": depth}
            for pri, url, depth in queued[:500]
        ],
    }


def _selector_counts(spec: Spec, frontier: Frontier | None) -> dict[str, int]:
    if frontier is None:
        return {}
    counts: dict[str, int] = {}
    for selector in spec.selectors:
        if selector == "yielding":
            counts[selector] = len(frontier.yielding_domains(limit=100_000))
        elif selector == "browser_queue":
            counts[selector] = len(frontier.read_browser_queue())
        else:
            counts[selector] = sum(
                1
                for d in frontier.pending_domains(limit=100_000)
                if frontier.domain_status(d) == selector
            )
    return counts


def plan_payload(state: DaemonState, text: str) -> tuple[dict[str, Any], int]:
    spec, errors = parse_spec_text(text, source="plan")
    if spec is None:
        return {"valid": False, "errors": errors}, 400
    frontier = state.frontier
    targets: list[dict[str, Any]] = [
        {
            "domain": domain,
            "status": frontier.domain_status(domain) if frontier else None,
        }
        for domain in spec.domains
    ]
    selector_counts = _selector_counts(spec, frontier)
    batch = int(spec.caps.get("browser_batch_pages") or 20)
    queue_len = len(frontier.read_browser_queue()) if frontier else 0
    projected = len(targets) + (queue_len + batch - 1) // max(1, batch)
    return {
        "valid": True,
        "name": spec.name,
        "kind": spec.kind,
        "targets": targets,
        "selectors": selector_counts,
        "projected_quanta": projected,
    }, 200


class ProvenanceResponse(BaseModel):
    domain: str = ""
    email: str = ""
    found_on: list[dict[str, Any]] = []
    seed_origin: list[dict[str, Any]] = []
