"""Seed discovery: where crawl targets come from (never hardcoded lists).

Sources, in order of trust:
  1. Project lead files (`leads/enriched/*.md` website column + HN emails file)
  2. crt.sh certificate-transparency subdomains (registrable mapping)
  3. Common Crawl index (already-crawled URLs per domain as page seeds)

Everything is parsed from files/APIs at runtime — add a lead to the
Markdown tables and the next cycle picks it up automatically. That is
what makes continuous mode useful: the seed set grows as research does.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

_DOMAIN_RE = re.compile(r"([a-z0-9][a-z0-9\-]+\.[a-z]{2,})")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_EXCLUDE_EXACT = {
    "linkedin.com", "github.com", "ycombinator.com", "crunchbase.com",
    "example.com", "example.org", "example.net", "acme.com", "gmail.com",
    "googlemail.com", "icloud.com", "protonmail.com", "proton.me",
    "outlook.com", "hotmail.com", "yahoo.com", "aol.com", "localhost",
}
_MULTI_SUFFIXES = ("co.uk", "ac.uk", "gov.uk", "com.au", "net.au", "co.jp", "com.br", "co.in")


def _registrable(host: str) -> str:
    host = host.lower().removeprefix("www.").rstrip(".")
    parts = host.split(".")
    if len(parts) >= 3 and ".".join(parts[-2:]) in _MULTI_SUFFIXES:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def domains_from_markdown_tables(root: Path) -> set[str]:
    """Website-column domains from every leads/enriched/*.md table."""
    out: set[str] = set()
    enriched = root / "leads" / "enriched"
    if not enriched.exists():
        return out
    for md in enriched.glob("*.md"):
        try:
            lines = md.read_text(errors="ignore").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.split("|")]
            if len(cells) < 3:
                continue
            site = cells[2].lower()
            if "not captured" in site:
                continue
            m = _DOMAIN_RE.search(site)
            if m and m.group(1) not in _EXCLUDE_EXACT:
                out.add(_registrable(m.group(1)))
    return out


def domains_from_hn_emails(root: Path) -> set[str]:
    """Company domains from personal/generic emails in hn-*-emails.md files."""
    out: set[str] = set()
    for md in (root / "leads" / "enriched").glob("hn-*-emails.md"):
        try:
            text = md.read_text(errors="ignore")
        except OSError:
            continue
        for dom in _EMAIL_RE.findall(text):
            dom = dom.lower()
            if dom not in _EXCLUDE_EXACT:
                out.add(_registrable(dom))
    return out


# HN/thread discovery scrapes every domain-like token from comments,
# including commenters' big-tech employers (amd.com alone brought 1,438
# ROCm contributor emails into the graph as "on-seed"). These registrable
# domains can never be 1-50 person startup leads: filtered at read time.
_BIGTECH_DENYLIST = {
    "amd.com", "nvidia.com", "intel.com", "google.com", "alphabet.com",
    "microsoft.com", "amazon.com", "aws.amazon.com", "apple.com", "meta.com",
    "facebook.com", "netflix.com", "cloudflare.com", "oracle.com", "ibm.com",
    "salesforce.com", "adobe.com", "cisco.com", "broadcom.com", "qualcomm.com",
    "samsung.com", "huawei.com", "tencent.com", "alibaba.com", "bytedance.com",
    "openai.com", "anthropic.com", "github.com", "gitlab.com", "stackoverflow.com",
    "wikipedia.org", "youtube.com", "twitter.com", "x.com", "linkedin.com",
    "reddit.com", "news.ycombinator.com", "producthunt.com", "techcrunch.com",
}


def discovered_domains(root: Path) -> set[str]:
    """Domains appended by discover_domains.py (leads/discovered-domains.tsv)."""
    tsv = root / "leads" / "discovered-domains.tsv"
    out: set[str] = set()
    if tsv.exists():
        for line in tsv.read_text(errors="ignore").splitlines():
            if line.strip():
                d = _registrable(line.split("\t")[0].strip())
                if d not in _BIGTECH_DENYLIST:
                    out.add(d)
    return out


# Western-only spec: registrable domains under these suffixes are excluded
# at read time (HN discovery scrapes them from comments/repos, e.g.
# ustc.edu.cn / tsinghua.edu.cn contributors via GitHub-header mining).
_NONWESTERN_SUFFIXES = (".cn", ".hk", ".jp", ".kr", ".tw", ".sg", ".ac.in", ".in")


def _western(d: str) -> bool:
    return not any(d == s.lstrip(".") or d.endswith(s) for s in _NONWESTERN_SUFFIXES)


def project_domains(root: Path, include_hn: bool = True) -> list[str]:
    domains = domains_from_markdown_tables(root)
    if include_hn:
        domains |= domains_from_hn_emails(root)
    domains |= discovered_domains(root)
    return sorted(d for d in domains if d not in _BIGTECH_DENYLIST and _western(d))


def _get_json(url: str, timeout: int = 40):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def crtsh_expand(domains: list[str], timeout: int = 45) -> list[str]:
    """New registrable domains from crt.sh subdomains of the input domains."""
    found: set[str] = set()
    base = {_registrable(d) for d in domains}
    for dom in sorted(base):
        try:
            rows = _get_json(f"https://crt.sh/?q=%25.{urllib.parse.quote(dom)}&output=json", timeout)
        except Exception as e:  # noqa: BLE001 - crt.sh is flaky (502s seen)
            log.debug("crt.sh failed for %s: %s", dom, e)
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            for name in (row.get("name_value") or "").split("\n"):
                name = name.strip().lower().lstrip("*.")
                if name and not any(x in name for x in ("github.io", "example.", "localhost")):
                    reg = _registrable(name)
                    if reg not in base and reg not in _EXCLUDE_EXACT:
                        found.add(reg)
    return sorted(found)


_CC_INDEX_CACHE: str | None = None
_CC_INDEX_TRIED = False


def commoncrawl_latest_index() -> str | None:
    # cached process-wide: the per-domain CC fallback in engine seeds would
    # otherwise re-fetch collinfo.json for every no-sitemap domain
    global _CC_INDEX_CACHE, _CC_INDEX_TRIED
    if _CC_INDEX_TRIED:
        return _CC_INDEX_CACHE
    _CC_INDEX_TRIED = True
    try:
        coll = _get_json("https://index.commoncrawl.org/collinfo.json", timeout=30)
        _CC_INDEX_CACHE = coll[0]["id"] if coll else None
        return _CC_INDEX_CACHE
    except Exception as e:  # noqa: BLE001
        log.debug("commoncrawl collinfo failed: %s", e)
        return None


def commoncrawl_seed_urls(domain: str, index: str | None = None, limit: int = 60,
                          priority_re: str = r"(about|team|contact|career|manifesto)") -> list[str]:
    """Already-crawled URLs for a domain from Common Crawl (priority paths first)."""
    index = index or commoncrawl_latest_index()
    if not index:
        return []
    url = (f"https://index.commoncrawl.org/{index}-index"
           f"?url={urllib.parse.quote(domain + '/*')}&output=json&limit=400&filter=status:200")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            raw = r.read().decode("utf-8", "ignore")
    except Exception as e:  # noqa: BLE001 - index 404/504s recorded by caller logging
        log.debug("commoncrawl index failed for %s: %s", domain, e)
        return []
    records = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except Exception:
            continue
    pri = [r["url"] for r in records if re.search(priority_re, r.get("url", ""), re.I)]
    rest = [r["url"] for r in records if r["url"] not in pri]
    seen: list[str] = []
    for u in pri + rest:
        if u not in seen:
            seen.append(u)
        if len(seen) >= limit:
            break
    return seen
