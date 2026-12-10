"""Scoped intel deposits, prioritised pending domains, per-cycle graph reorganisation."""
from __future__ import annotations

import logging
import re
import time
from pathlib import Path

from ..core.config import FREEMAIL_DOMAINS, GENERIC_LOCALPARTS, PLACEHOLDER_DOMAINS
from ..store.graphdb import GraphDB

log = logging.getLogger(__name__)

_JUNK_LOCAL = re.compile(r"^(\$|[0-9a-f]{24,}$|.*@.*@)")
_VALIDATION_DOMAINS = (
    "dmarc-reports.cloudflare.net", "easydmarc.eu", "dmarc.olemacorp.com",
    "red.umbrella.com", "rua.easydmarc.eu", "ruf.easydmarc.eu",
    "user.noreply.gitee.com", "users.noreply.github.com",
)


def is_junk_email(email: str) -> bool:
    e = email.lower().strip()
    if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", e):
        return True
    local, _, dom = e.partition("@")
    if local.startswith("$") or re.fullmatch(r"[0-9a-f]{24,}", local):
        return True
    if any(dom == d or dom.endswith("." + d) for d in _VALIDATION_DOMAINS):
        return True
    if dom in {"example.com", "example.test", "example.org", "example.net", "acme.com"}:
        return True
    # reserved TLDs used as demo fixtures (portal.example, x.test, ...)
    if dom.rsplit(".", 1)[-1] in {"example", "test", "invalid", "localhost"}:
        return True
    if local.split("+")[0].startswith("dmarc") or any("dmarc" in p for p in dom.split(".")):
        return True
    if local[:1] in {"+", "-", "%"}:
        return True
    if dom.rsplit(".", 1)[-1] in {"json", "mp4", "dmg", "png", "jpg", "jpeg",
                                   "gif", "webm", "mp3", "exe", "dll", "tar",
                                   "gz", "html", "htm", "php", "js", "css", "xml"}:
        return True
    if dom in PLACEHOLDER_DOMAINS or dom == "anonaddy.com" or dom.endswith(".anonaddy.com") \
            or ".anonaddy." in dom:
        return True
    return False


ASSET_EXTS = frozenset({
    "svg", "png", "jpg", "jpeg", "gif", "webp", "ico", "bmp", "css", "js", "mjs",
    "woff", "woff2", "ttf", "otf", "eot", "pdf", "zip", "gz", "tar", "7z",
    "mp4", "mov", "webm", "mp3", "wav", "ogg", "exe", "dmg", "pkg", "deb", "rpm",
})


def is_asset_url(url: str) -> bool:
    from urllib.parse import urlparse

    tail = urlparse(url).path.rsplit("/", 1)[-1].lower()
    return "." in tail and tail.rsplit(".", 1)[-1] in ASSET_EXTS


def on_target(email: str, seed_domains: set[str]) -> bool:
    """True if the email's domain is (a subdomain of) a seed domain."""
    dom = email.partition("@")[2].lower()
    return any(dom == s or dom.endswith("." + s) for s in seed_domains)


def _reclassify(email: str, seed_domains: set[str]) -> str:
    """Kind against the seed set (not the email's own domain, which would
    make everything 'personal'): generic wordlist -> generic, freemail ->
    personal_freemail, on-seed -> personal, otherwise third_party."""
    local, _, dom = email.partition("@")
    dom = dom.lower().rstrip(".")
    base = local.lower().split("+")[0]
    if dom in PLACEHOLDER_DOMAINS or base in {"example", "test", "user"}:
        return "placeholder"
    if base in GENERIC_LOCALPARTS:
        return "generic"
    if dom in FREEMAIL_DOMAINS:
        return "personal_freemail"
    if any(dom == s or dom.endswith("." + s) for s in seed_domains):
        return "personal"
    return "third_party"


def prioritise(domains: list[str], graph: GraphDB | None, seed_set: set[str]) -> list[str]:
    """Order pending domains by expected email yield.

    Score: graph degree (edges touching the domain node) is the strongest
    cheap signal; previously-discovered domains with maintainer/
    contributor edges rank above cold seeds. Ties break alphabetically
    for determinism (same order every cycle unless the graph changed).
    One pass over email nodes + one degree query, not one scan per domain.
    """
    if graph is None or not domains:
        return sorted(domains)
    wanted = {d.lower().removeprefix("www.").split(":")[0] for d in domains}
    degree: dict[str, int] = {}
    email_count: dict[str, int] = {}
    try:
        with graph._lock:
            for label, deg in graph._conn.execute(
                "SELECT n.label, COUNT(e.src) FROM nodes n "
                "LEFT JOIN edges e ON e.src=n.id "
                "WHERE n.kind='domain' GROUP BY n.id"
            ):
                if label in wanted:
                    degree[label] = degree.get(label, 0) + int(deg or 0)
            for label, deg in graph._conn.execute(
                "SELECT n.label, COUNT(e.dst) FROM nodes n "
                "LEFT JOIN edges e ON e.dst=n.id "
                "WHERE n.kind='domain' GROUP BY n.id"
            ):
                if label in wanted:
                    degree[label] = degree.get(label, 0) + int(deg or 0)
            for (em,) in graph._conn.execute(
                "SELECT label FROM nodes WHERE kind='email'"
            ).fetchall():
                h = em.partition("@")[2].lower()
                if h in wanted:
                    email_count[h] = email_count.get(h, 0) + 1
                else:  # subdomain of a wanted domain: try each suffix of h
                    parts = h.split(".")
                    for i in range(1, len(parts) - 1):
                        suffix = ".".join(parts[i:])
                        if suffix in wanted:
                            email_count[suffix] = email_count.get(suffix, 0) + 1
                            break
    except Exception as exc:  # noqa: BLE001 - prioritisation must never break a cycle
        log.warning("prioritise degraded to alphabetical: %s", exc)
        return sorted(domains)
    scored = []
    for d in domains:
        key = d.lower().removeprefix("www.").split(":")[0]
        score = degree.get(key, 0) + 2 * email_count.get(key, 0)
        scored.append((-score, d))
    scored.sort()
    return [d for _, d in scored]


def reorganise(graph: GraphDB, seed_domains: set[str], out_dir: Path) -> dict:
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
        return {"ts": time.time(), "skipped": "empty_seed_domains",
                "before": before, "after": before, "seed_domains": 0}
    removed_emails = 0
    pruned_noise = 0
    pruned_generic = 0
    reclassified = 0
    with graph._lock:
        # snapshot first: mutating while iterating a cursor is asking for trouble
        rows = graph._conn.execute(
            "SELECT id, label, props FROM nodes WHERE kind='email'"
        ).fetchall()
        # provenance per email: is every source github/npm? Those are the
        # expansion-noise floods (fork-world contributors); an off-seed
        # email with ANY other provenance (seed page, HN, registry
        # maintainer at the seed domain, DNS) is kept.
        sources: dict[int, list[str]] = {}
        for dst, src in graph._conn.execute(
            "SELECT dst, source FROM edges WHERE dst IN "
            "(SELECT id FROM nodes WHERE kind='email')"
        ).fetchall():
            sources.setdefault(dst, []).append((src or "").lower())
        seeds = {s.lower().removeprefix("www.") for s in seed_domains}
        for nid, label, props_json in rows:
            srcs = sources.get(nid, [])
            noise_only = bool(srcs) and all(
                ("github" in s or "npmjs" in s or "gitee" in s) for s in srcs)
            if is_junk_email(label) or (noise_only and not on_target(label, seeds)):
                graph._conn.execute("DELETE FROM edges WHERE dst=? OR src=?", (nid, nid))
                graph._conn.execute("DELETE FROM nodes WHERE id=?", (nid,))
                removed_emails += 1
                if noise_only and not is_junk_email(label):
                    pruned_noise += 1
                continue
            props = _json.loads(props_json or "{}")
            new_kind = _reclassify(label, seeds)
            if new_kind in ("generic", "placeholder"):
                graph._conn.execute("DELETE FROM edges WHERE dst=? OR src=?", (nid, nid))
                graph._conn.execute("DELETE FROM nodes WHERE id=?", (nid,))
                pruned_generic += 1
                continue
            if props.get("kind") != new_kind:
                props["kind"] = new_kind
                graph._conn.execute(
                    "UPDATE nodes SET props=? WHERE id=?", (_json.dumps(props), nid))
                reclassified += 1
        graph._conn.execute(
            "DELETE FROM nodes WHERE kind='person' AND id NOT IN "
            "(SELECT src FROM edges WHERE rel='has_email')"
        )
        graph._conn.commit()
    after = graph.stats()
    report = {
        "ts": time.time(),
        "before": before,
        "after": after,
        "removed_junk_emails": removed_emails,
        "pruned_github_npm_noise": pruned_noise,
        "pruned_generic": pruned_generic,
        "reclassified": reclassified,
        "seed_domains": len(seed_domains),
    }
    try:
        (out_dir / "reorg-report.json").write_text(_json.dumps(report, indent=1), encoding="utf-8")
    except Exception:
        pass
    log.info("reorganise: removed_junk=%d reclassified=%d before=%s after=%s",
             removed_emails, reclassified, before, after)
    return report
