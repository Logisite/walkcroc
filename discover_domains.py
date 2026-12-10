#!/usr/bin/env python3
"""Domain discovery: find NEW company domains from every source we have
proven, append them (with provenance) to leads/discovered-domains.tsv.

Sources (all append-only, deduped against the registry + prior TSV):
  yc          exhaustive YC batches via yc-oss JSON mirror (2024–2026)
  hn          every 2026 "Who is hiring?" thread (Algolia ID discovery +
              Firebase comment fetch), emails + external links per comment
  hn-show     Show HN AI stories 2026 (Algolia), story-url domains
  crtsh       certificate-transparency subdomain expansion (opt-in, slow)
  outbound    homepage outbound-link graph expansion (freq >= 2 seeds)
  gh-trending GitHub trending owners -> profile blog domains (opt-in, API)

The TSV is the append-only source of truth for expansion:
  domain \t source \t detail \t iso-ts
`seeds.project_domains` merges it into crawl seeds, and
`make_registry.py` folds it into leads/all-domains.txt.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from crawler.seeds import _registrable, project_domains  # noqa: E402

ROOT = Path("/root/projects/internship")
TSV = ROOT / "leads" / "discovered-domains.tsv"
REGISTRY = ROOT / "leads" / "all-domains.txt"

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
URL_RE = re.compile(r"https?://([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
FREEMAIL = {"gmail.com", "icloud.com", "protonmail.com", "proton.me", "outlook.com",
            "hotmail.com", "yahoo.com", "aol.com", "googlemail.com"}
PLATFORM = {
    "linkedin.com", "github.com", "twitter.com", "x.com", "youtube.com",
    "facebook.com", "instagram.com", "google.com", "microsoft.com", "apple.com",
    "w3.org", "schema.org", "gravatar.com", "fonts.googleapis.com",
    "fonts.gstatic.com", "cdn.jsdelivr.net", "unpkg.com", "cdnjs.cloudflare.com",
    "githubusercontent.com", "ycombinator.com", "news.ycombinator.com",
    "crunchbase.com", "wellfound.com", "angel.co", "producthunt.com",
    "facebook.net", "doubleclick.net", "googletagmanager.com", "google-analytics.com",
}
YC_SLUGS = ["winter-2024", "summer-2024", "fall-2024", "winter-2025", "spring-2025",
            "summer-2025", "fall-2025", "winter-2026", "spring-2026", "summer-2026", "fall-2026"]


def http_get(url: str, timeout: int = 30, raw: bool = False):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research; domain-discovery)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    return data if raw else json.loads(data.decode("utf-8", "ignore"))


def load_known() -> set[str]:
    known: set[str] = set()
    if TSV.exists():
        for line in TSV.read_text(errors="ignore").splitlines():
            if line.strip():
                known.add(_registrable(line.split("\t")[0].strip()))
    if REGISTRY.exists():
        for line in REGISTRY.read_text(errors="ignore").splitlines():
            m = re.match(r"^([a-z0-9][a-z0-9.-]+\.[a-z]{2,})\b", line.strip().lower())
            if m:
                known.add(_registrable(m.group(1)))
    return known


class Appender:
    def __init__(self, known: set[str]):
        self.known = known
        self.fh = open(TSV, "a", encoding="utf-8")
        self.added = 0

    def add(self, domain: str, source: str, detail: str = "") -> bool:
        d = _registrable((domain or "").strip().lower())
        if not d or "." not in d or d in self.known or d in PLATFORM:
            return False
        if d in FREEMAIL:
            return False
        self.known.add(d)
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
        detail = (detail or "").replace("\t", " ")[:200]
        self.fh.write(f"{d}\t{source}\t{detail}\t{ts}\n")
        self.fh.flush()
        self.added += 1
        return True

    def close(self):
        self.fh.close()


# ---------------------------------------------------------------- YC ---
def source_yc(app: Appender, slugs: list[str]) -> dict:
    stats = {"companies": 0, "new": 0}
    for slug in slugs:
        try:
            data = http_get(f"https://yc-oss.github.io/api/batches/{slug}.json", timeout=40)
        except Exception as e:  # noqa: BLE001
            print(f"yc {slug} ERR {type(e).__name__}", flush=True)
            continue
        if not isinstance(data, list):
            continue
        for c in data:
            stats["companies"] += 1
            site = c.get("website") or ""
            m = URL_RE.search(site) or re.search(r"([a-z0-9.-]+\.[a-z]{2,})", site.lower())
            if not m:
                continue
            detail = f"{c.get('name','')}|{c.get('batch','')}|team={c.get('team_size')}|{c.get('status','')}"
            if app.add(m.group(1), f"yc:{slug}", detail):
                stats["new"] += 1
        print(f"yc {slug}: companies={stats['companies']} new_total={app.added}", flush=True)
    return stats


# ----------------------------------------------------------------- HN ---
def _hn_thread_ids(months: set[str]) -> dict[str, str]:
    """month '2026-01' -> thread objectID via Algolia story search."""
    out: dict[str, str] = {}
    try:
        data = http_get("https://hn.algolia.com/api/v1/search_by_date?"
                        + urllib.parse.urlencode({"query": "Who is hiring?", "tags": "story", "hitsPerPage": 100}))
    except Exception as e:  # noqa: BLE001
        print("algolia threads ERR", e, flush=True)
        return out
    pat = re.compile(r"Who is hiring\?\s*\(([A-Za-z]+) (\d{4})\)", re.I)
    for h in data.get("hits", []):
        m = pat.search(h.get("title") or "")
        if not m:
            continue
        month_num = {"january":1,"february":2,"march":3,"april":4,"may":5,"june":6,"july":7,"august":8,"september":9,"october":10,"november":11,"december":12}[m.group(1).lower()]
        key = f"{m.group(2)}-{month_num:02d}"
        if key in months and key not in out:
            out[key] = h["objectID"]
    return out


def _firebase_item(item_id: str) -> dict | None:
    try:
        return http_get(f"https://hacker-news.firebaseio.com/v0/item/{item_id}.json", timeout=20)
    except Exception:
        return None


def source_hn_threads(app: Appender, months: list[str], workers: int = 16) -> dict:
    stats = {"threads": 0, "comments": 0, "new": 0}
    ids = _hn_thread_ids(set(months))
    print("hn threads found:", ids, flush=True)
    for month, tid in sorted(ids.items()):
        top = _firebase_item(tid) or {}
        kids = top.get("kids") or []
        stats["threads"] += 1
        with ThreadPoolExecutor(max_workers=workers) as pool:
            items = list(pool.map(_firebase_item, [str(k) for k in kids]))
        for it in items:
            if not it:
                continue
            stats["comments"] += 1
            text = re.sub(r"<[^>]+>", " ", it.get("text") or "")
            user = it.get("by") or "?"
            for dom in EMAIL_RE.findall(text):
                dom = dom.lower()
                if dom not in FREEMAIL and app.add(dom, f"hn:{month}", f"user={user}"):
                    stats["new"] += 1
            for dom in URL_RE.findall(text):
                if app.add(dom, f"hn-link:{month}", f"user={user}"):
                    stats["new"] += 1
        print(f"hn {month} (thread {tid}): comments={stats['comments']} new_total={app.added}", flush=True)
    return stats


def source_hn_show(app: Appender, hits: int = 100) -> dict:
    stats = {"new": 0}
    try:
        data = http_get("https://hn.algolia.com/api/v1/search_by_date?"
                        + urllib.parse.urlencode({"query": "Show HN AI", "tags": "story", "hitsPerPage": hits}))
    except Exception as e:  # noqa: BLE001
        return {**stats, "error": type(e).__name__}
    for h in data.get("hits", []):
        url = h.get("url") or ""
        m = URL_RE.search(url)
        if m and app.add(m.group(1), "hn-show", f"{h.get('author')} {h.get('title','')[:80]}"):
            stats["new"] += 1
    return stats


# ------------------------------------------------------------- outbound ---
def source_outbound(app: Appender, seeds: list[str], min_freq: int = 2) -> dict:
    import httpx
    from bs4 import BeautifulSoup

    counter: Counter[str] = Counter()
    first_seed: dict[str, str] = {}
    own = {_registrable(d) for d in seeds}
    with httpx.Client(timeout=12, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0 (lead-research)"}) as client:
        for dom in seeds:
            for scheme in ("https", "http"):
                try:
                    r = client.get(f"{scheme}://{dom}/")
                    if r.status_code < 400:
                        break
                except Exception:
                    continue
            else:
                continue
            try:
                soup = BeautifulSoup(r.text, "html.parser")
            except Exception:
                continue
            seen_here: set[str] = set()
            for a in soup.select("a[href]"):
                href = a.get("href") or ""
                m = URL_RE.search(href)
                if not m:
                    continue
                reg = _registrable(m.group(1))
                if reg in own or reg in PLATFORM:
                    continue
                if reg not in seen_here:
                    counter[reg] += 1
                    seen_here.add(reg)
                    first_seed.setdefault(reg, dom)
    stats = {"candidates": len(counter), "new": 0}
    for dom, n in counter.most_common():
        if n >= min_freq and app.add(dom, "outbound", f"from={first_seed.get(dom)} freq={n}"):
            stats["new"] += 1
    return stats


# --------------------------------------------------------------- crt.sh ---
def source_crtsh(app: Appender, seeds) -> dict:
    from crawler import seeds as seedlib

    stats = {"new": 0}
    try:
        for dom in seedlib.crtsh_expand(seeds):
            if app.add(dom, "crtsh", ""):
                stats["new"] += 1
    except Exception as e:  # noqa: BLE001
        stats["error"] = type(e).__name__
    return stats


# --------------------------------------------------------- gh trending ---
def source_gh_trending(app: Appender, max_users: int = 25) -> dict:
    import httpx
    from bs4 import BeautifulSoup

    stats = {"owners": 0, "new": 0, "errors": []}
    try:
        with httpx.Client(timeout=20, headers={"User-Agent": "Mozilla/5.0"}) as client:
            html = client.get("https://github.com/trending?since=daily").text
    except Exception as e:  # noqa: BLE001
        return {**stats, "error": type(e).__name__}
    soup = BeautifulSoup(html, "html.parser")
    owners: list[str] = []
    for a in soup.select("h2 a[href]"):
        href = a.get("href") or ""
        parts = [p for p in href.split("/") if p]
        if len(parts) >= 2 and parts[0] not in owners:
            owners.append(parts[0])
    for owner in owners[:max_users]:
        stats["owners"] += 1
        try:
            req = urllib.request.Request(f"https://api.github.com/users/{owner}",
                                         headers={"User-Agent": "lead-research", "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                u = json.load(r)
        except Exception as e:  # noqa: BLE001 - API quota: record and move on
            stats["errors"].append(f"{owner}:{type(e).__name__}")
            continue
        blog = u.get("blog") or ""
        m = URL_RE.search(blog if blog.startswith("http") else f"https://{blog}")
        if m and app.add(m.group(1), "gh-trending", f"owner={owner}"):
            stats["new"] += 1
        time.sleep(0.5)
    return stats


def main():
    ap = argparse.ArgumentParser(description="Discover NEW company domains from HN/YC/crt.sh/outbound/GitHub-trending.")
    ap.add_argument("--sources", default="yc,hn",
                    help="comma list: yc,hn,hn-show,outbound,crtsh,gh-trending")
    ap.add_argument("--yc-batches", default="all", help="'all' (2024-2026: 11 batches) or comma slugs")
    ap.add_argument("--hn-months", default="2026-01,2026-02,2026-03,2026-04,2026-05,2026-06,2026-07,2026-08,2026-09,2026-10",
                    help="comma list YYYY-MM (Nov/Dec 2026 already done — excluded by default)")
    ap.add_argument("--outbound-min-freq", type=int, default=2)
    args = ap.parse_args()

    app = Appender(load_known())
    wanted = [s.strip() for s in args.sources.split(",") if s.strip()]
    summary = {}
    try:
        if "yc" in wanted:
            slugs = YC_SLUGS if args.yc_batches == "all" else [s.strip() for s in args.yc_batches.split(",") if s.strip()]
            summary["yc"] = source_yc(app, slugs)
        if "hn" in wanted:
            summary["hn"] = source_hn_threads(app, [m.strip() for m in args.hn_months.split(",") if m.strip()])
        if "hn-show" in wanted:
            summary["hn-show"] = source_hn_show(app)
        if "outbound" in wanted:
            summary["outbound"] = source_outbound(app, project_domains(ROOT, include_hn=True), min_freq=args.outbound_min_freq)
        if "crtsh" in wanted:
            summary["crtsh"] = source_crtsh(app, project_domains(ROOT, include_hn=True))
        if "gh-trending" in wanted:
            summary["gh-trending"] = source_gh_trending(app)
    finally:
        app.close()
    print("DISCOVERY SUMMARY:", json.dumps(summary, default=str)[:2000], flush=True)
    print(f"TOTAL NEW APPENDED: {app.added} -> {TSV}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
