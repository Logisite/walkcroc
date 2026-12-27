"""Scoped deposits, prioritised domains, graph reorganisation."""

from __future__ import annotations

import contextlib
import logging
import re
import time
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from walkcroc.kernel.config import GOVERNMENT_DOMAINS, PLACEHOLDER_DOMAINS
from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph.kinds import classify_email
from walkcroc.kernel.graph.models import Edge, Node

log = logging.getLogger(__name__)

_JUNK_LOCAL = re.compile(r"^(\$|[0-9a-f]{24,}$|.*@.*@)")
_VALIDATION_DOMAINS = (
    "dmarc-reports.cloudflare.net",
    "easydmarc.eu",
    "dmarc.olemacorp.com",
    "red.umbrella.com",
    "rua.easydmarc.eu",
    "ruf.easydmarc.eu",
    "user.noreply.gitee.com",
    "users.noreply.github.com",
)


def _junk_local(local: str) -> bool:
    if local.startswith("$") or re.fullmatch(r"[0-9a-f]{24,}", local):
        return True
    if local.split("+")[0].startswith("dmarc"):
        return True
    return local[:1] in {"+", "-", "%"}


def _is_government(dom: str) -> bool:
    return any(dom == d or dom.endswith("." + d) for d in GOVERNMENT_DOMAINS)


def _junk_domain(dom: str) -> bool:
    if any(dom == d or dom.endswith("." + d) for d in _VALIDATION_DOMAINS):
        return True
    if dom in {"example.com", "example.test", "example.org", "example.net", "acme.com"}:
        return True
    if any("dmarc" in part for part in dom.split(".")):
        return True
    if _is_government(dom):
        return True
    if _junk_tld(dom):
        return True
    return _junk_placeholder(dom)


def _junk_tld(dom: str) -> bool:
    tld = dom.rsplit(".", 1)[-1]
    if tld in {"example", "test", "invalid", "localhost"}:
        return True
    return tld in {
        "json",
        "mp4",
        "dmg",
        "png",
        "jpg",
        "jpeg",
        "gif",
        "webm",
        "mp3",
        "exe",
        "dll",
        "tar",
        "gz",
        "html",
        "htm",
        "php",
        "js",
        "css",
        "xml",
    }


def _junk_placeholder(dom: str) -> bool:
    return bool(
        dom in PLACEHOLDER_DOMAINS
        or dom == "anonaddy.com"
        or dom.endswith(".anonaddy.com")
        or ".anonaddy." in dom
    )


def is_junk_email(email: str) -> bool:
    e = email.lower().strip()
    if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", e):
        return True
    local, _, dom = e.partition("@")
    return _junk_local(local) or _junk_domain(dom)


ASSET_EXTS = frozenset(
    {
        "svg",
        "png",
        "jpg",
        "jpeg",
        "gif",
        "webp",
        "ico",
        "bmp",
        "css",
        "js",
        "mjs",
        "woff",
        "woff2",
        "ttf",
        "otf",
        "eot",
        "pdf",
        "zip",
        "gz",
        "tar",
        "7z",
        "mp4",
        "mov",
        "webm",
        "mp3",
        "wav",
        "ogg",
        "exe",
        "dmg",
        "pkg",
        "deb",
        "rpm",
    }
)


def is_asset_url(url: str) -> bool:
    from urllib.parse import urlparse

    tail = urlparse(url).path.rsplit("/", 1)[-1].lower()
    return "." in tail and tail.rsplit(".", 1)[-1] in ASSET_EXTS


def on_target(email: str, seed_domains: set[str]) -> bool:
    """True if the email's domain is (a subdomain of) a seed domain."""
    dom = email.partition("@")[2].lower()
    return any(dom == s or dom.endswith("." + s) for s in seed_domains)


def reclassify(email: str, seed_domains: set[str]) -> str:
    """Backwards-compatible alias for the canonical classifier."""
    return classify_email(email, seed_domains)


def _add_degree(
    session: Session,
    wanted: set[str],
    degree: dict[str, int],
    query: Select[str, int],
) -> None:
    for label, deg in session.execute(query).all():
        if label in wanted:
            degree[str(label)] = degree.get(str(label), 0) + int(deg or 0)


def _count_emails(session: Session, wanted: set[str]) -> dict[str, int]:
    email_count: dict[str, int] = {}
    rows = session.execute(select(Node.label).where(Node.kind == "email")).all()
    for (em,) in rows:
        h = str(em).partition("@")[2].lower()
        if h in wanted:
            email_count[h] = email_count.get(h, 0) + 1
        else:
            parts = h.split(".")
            for i in range(1, len(parts) - 1):
                suffix = ".".join(parts[i:])
                if suffix in wanted:
                    email_count[suffix] = email_count.get(suffix, 0) + 1
                    break
    return email_count


def _graph_scores(
    graph: GraphDB, wanted: set[str]
) -> tuple[dict[str, int], dict[str, int]]:
    degree: dict[str, int] = {}
    with graph.transaction() as session:
        out_q = (
            select(Node.label, func.count(Edge.src))
            .outerjoin(Edge, Edge.src == Node.id)
            .where(Node.kind == "domain")
            .group_by(Node.id, Node.label)
        )
        in_q = (
            select(Node.label, func.count(Edge.dst))
            .outerjoin(Edge, Edge.dst == Node.id)
            .where(Node.kind == "domain")
            .group_by(Node.id, Node.label)
        )
        _add_degree(session, wanted, degree, out_q)
        _add_degree(session, wanted, degree, in_q)
        email_count = _count_emails(session, wanted)
    return degree, email_count


def prioritise(
    domains: list[str], graph: GraphDB | None, seed_set: set[str]
) -> list[str]:
    """Order pending domains by expected email yield.

    Score blends the structural signals with the analysis layer: graph
    degree and found emails stay the base, and global PageRank plus
    community size (graph analysis) rank structurally central domains
    above raw degree alone. Ties break alphabetically for determinism
    (same order every cycle unless the graph changed). One email pass,
    one degree query and one analysis snapshot, not one scan per domain.
    """
    if graph is None or not domains:
        return sorted(domains)
    from walkcroc.kernel.graph.analysis import domain_signals

    wanted = {d.lower().removeprefix("www.").split(":")[0] for d in domains}
    try:
        degree, email_count = _graph_scores(graph, wanted)
        signals = domain_signals(graph)
    except Exception as exc:
        log.warning("prioritise degraded to alphabetical: %s", exc)
        return sorted(domains)
    scored: list[tuple[float, str]] = []
    for d in domains:
        key = d.lower().removeprefix("www.").split(":")[0]
        signal = signals.get(key, {})
        score = (
            degree.get(key, 0)
            + 2 * email_count.get(key, 0)
            + 1000.0 * signal.get("pagerank", 0.0)
            + signal.get("community", 0.0)
        )
        scored.append((-score, d))
    scored.sort()
    return [d for _, d in scored]


def _delete_email_nodes(session: Session, nid: int) -> None:
    session.execute(delete(Edge).where(or_(Edge.dst == nid, Edge.src == nid)))
    session.execute(delete(Node).where(Node.id == nid))


def _noise_only(srcs: list[str]) -> bool:
    return bool(srcs) and all(
        ("github" in s or "npmjs" in s or "gitee" in s) for s in srcs
    )


def _sweep_row(
    session: Session,
    nid: int,
    label: str,
    props_json: str | None,
    srcs: list[str],
    seeds: set[str],
) -> tuple[int, int, int, int]:
    import json as _json

    removed = noise = generic = reclassified = 0
    noise_only = _noise_only(srcs)
    if is_junk_email(label) or (noise_only and not on_target(label, seeds)):
        _delete_email_nodes(session, nid)
        removed = 1
        if noise_only and not is_junk_email(label):
            noise = 1
        return removed, noise, generic, reclassified
    props = _json.loads(props_json or "{}")
    new_kind = reclassify(label, seeds)
    if new_kind in ("generic", "placeholder"):
        _delete_email_nodes(session, nid)
        return removed, noise, 1, reclassified
    if props.get("kind") != new_kind:
        props["kind"] = new_kind
        node = session.get(Node, nid)
        if node is not None:
            node.props = _json.dumps(props)
        reclassified = 1
    return removed, noise, generic, reclassified


def _sweep(session: Session, seed_domains: set[str]) -> tuple[int, int, int, int]:
    removed_emails = 0
    pruned_noise = 0
    pruned_generic = 0
    reclassified = 0
    rows = session.execute(
        select(Node.id, Node.label, Node.props).where(Node.kind == "email")
    ).all()
    email_ids = select(Node.id).where(Node.kind == "email")
    sources: dict[int, list[str]] = {}
    for dst, src in session.execute(
        select(Edge.dst, Edge.source).where(Edge.dst.in_(email_ids))
    ).all():
        sources.setdefault(int(dst), []).append((src or "").lower())
    seeds = {s.lower().removeprefix("www.") for s in seed_domains}
    for nid, label, props_json in rows:
        r, n, g, c = _sweep_row(
            session, int(nid), str(label), props_json, sources.get(int(nid), []), seeds
        )
        removed_emails += r
        pruned_noise += n
        pruned_generic += g
        reclassified += c
    session.execute(
        delete(Node).where(
            and_(
                Node.kind == "person",
                Node.id.notin_(select(Edge.src).where(Edge.rel == "has_email")),
            )
        )
    )
    return removed_emails, pruned_noise, pruned_generic, reclassified


def reorganise(graph: GraphDB, seed_domains: set[str], out_dir: Path) -> dict[str, Any]:
    """Junk-sweep + reclassify + prune. Returns before/after counts.

    Deletes: junk emails (tokens/validation/demo), person nodes with no
    remaining email edge. Rewrites each surviving email node's `kind`
    prop with a fresh classification against its own domain. Writes a
    `reorg-report.json` sidecar so the pass itself is auditable.
    """
    import json as _json

    before = graph.stats()
    if not seed_domains:
        log.warning("reorganise skipped: seed_domains is empty (graph untouched)")
        return {
            "ts": time.time(),
            "skipped": "empty_seed_domains",
            "before": before,
            "after": before,
            "seed_domains": 0,
        }
    with graph.transaction() as session:
        removed_emails, pruned_noise, pruned_generic, reclassified = _sweep(
            session, seed_domains
        )
    after = graph.stats()
    analysis: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        from walkcroc.kernel.graph.analysis import label_communities, merge_candidates

        analysis = {
            "merge_candidates": merge_candidates(graph, limit=10),
            "label_inference": label_communities(graph, limit=10),
        }
    report = {
        "ts": time.time(),
        "before": before,
        "after": after,
        "removed_junk_emails": removed_emails,
        "pruned_github_npm_noise": pruned_noise,
        "pruned_generic": pruned_generic,
        "reclassified": reclassified,
        "seed_domains": len(seed_domains),
        "analysis": analysis,
    }
    with contextlib.suppress(Exception):
        (out_dir / "reorg-report.json").write_text(
            _json.dumps(report, indent=1), encoding="utf-8"
        )
    log.info(
        "reorganise: removed_junk=%d reclassified=%d before=%s after=%s",
        removed_emails,
        reclassified,
        before,
        after,
    )
    return report
