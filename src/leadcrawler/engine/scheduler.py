"""Scheduler: prioritised forward search + periodic graph reorganisation.

Why this exists: unguided expansion floods the graph with fork-world
noise (contributors at unrelated big-tech domains). The scheduler fixes
that with three mechanisms:

1. **Scoped intel** — collectors only deposit person/email edges whose
   domain is the crawled domain, a known seed, or an org's own
   maintainers. Everything else is counted as `noise_skipped`, never
   written as a lead-grade node.
2. **Priority queue** — pending domains are ordered by expected yield:
   recent discovery first, then graph-degree (domains connected to many
   people/repos), then alphabetical. Forward search therefore spends
   compute where emails actually are.
3. **Reorganise pass** — runs each cycle: junk-sweep (tokens, validation
   mailboxes, placeholders, noreply), re-classify kinds with the current
   wordlists, prune person nodes with no email edge, and rewrite the
   summary. Node counts only ever go down-or-right; lead-grade counts
   are what `stats` reports.
"""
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
    # DMARC validation mailboxes from DNS intel: dmarc@..., xxx@dmarc.*,
    # xxx@*.dmarcanalyzer.com, xxx@inbox.ondmarc.com, xxx@rua.powerdmarc.com
    # — plumbing, never people (any domain label containing "dmarc")
    if local.split("+")[0].startswith("dmarc") or any("dmarc" in p for p in dom.split(".")):
        return True
    # URL/scrape artifacts: localpart starting with +, - or % (+hn@, --data@)
    if local[:1] in {"+", "-", "%"}:
        return True
    # file-extension TLDs from binary/doc URLs (--data@request.json, x@cameras.mp4)
    if dom.rsplit(".", 1)[-1] in {"json", "mp4", "dmg", "png", "jpg", "jpeg",
                                   "gif", "webm", "mp3", "exe", "dll", "tar",
                                   "gz", "html", "htm", "php", "js", "css", "xml"}:
        return True
    # placeholder/register domains + disposable relay aliases (anonaddy)
    if dom in PLACEHOLDER_DOMAINS or dom == "anonaddy.com" or dom.endswith(".anonaddy.com") \
            or ".anonaddy." in dom:
        return True
    return False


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
        # Empty seed set = env/config failure upstream (e.g. INTERNSHIP_ROOT
        # lost on relaunch -> zero project domains). Running anyway would
        # prune every seed-domain email as off-seed noise (observed live
        # 2026-12-10: 459 legit maintainer emails deleted). Refuse.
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
            # match bare "github" too: clone-lane sources also appear as
            # "github:Owner/repo" / "github:Owner/repo:HEAD:path" (no .com),
            # which evaded the earlier github.com-only check (terrchen@ case)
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
                # user directive: generic functional boxes are not leads and
                # are not kept in the graph at all (raw sightings remain in
                # results.jsonl / browser_results / deep_results)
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
