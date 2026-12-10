#!/usr/bin/env python3
"""leadcrawler — single-file module (generated from src/leadcrawler; package is source of truth)."""
from __future__ import annotations
import argparse, hashlib, heapq, html as html_lib, json, logging, random, re, signal, sqlite3, sys, threading, time, urllib.parse, urllib.request, xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse
try:
    import httpx
except Exception:
    httpx = None
try:
    from bs4 import BeautifulSoup
except Exception:
    BeautifulSoup = None
try:
    from protego import Protego
except Exception:
    Protego = None

# ======================================================================
# SECTION: core/config.py
# ======================================================================

import os
from dataclasses import dataclass, field
from pathlib import Path


PROJECT_ROOT = Path(os.environ.get("INTERNSHIP_ROOT", "/root/projects/internship"))
DEFAULT_OUT_DIR = PROJECT_ROOT / "leads" / "crawl-output"


@dataclass
class CrawlConfig:
    """Runtime configuration for one crawl run."""

    # --- output locations (append-only; safe to resume into same dir) ---
    out_dir: Path = DEFAULT_OUT_DIR
    results_name: str = "results.jsonl"      # one JSON object per fetched page
    log_name: str = "crawler.log"
    db_name: str = "frontier.db"             # SQLite resume/dedupe state
    stop_name: str = "STOP"                  # touch to stop gracefully

    # --- concurrency / pacing ---
    workers: int = 16                        # domain-level worker threads
    delay_seconds: float = 0.8               # min delay between pages of same domain
    per_domain_concurrency: int = 1          # pages of one domain fetched in parallel (1 = sequential, polite)

    # --- crawl shape ---
    max_pages_per_domain: int = 10
    max_depth: int = 2                       # homepage=0, followed links=1, their links=2
    domain_time_budget: int = 120            # seconds per domain, hard cap
    max_domains_per_cycle: int = 40          # continuous mode batch size
    cycle_sleep_seconds: int = 300           # pause between continuous cycles

    # --- fetch policy ---
    timeout_seconds: float = 25.0
    max_bytes: int = 2_000_000               # response size cap per page
    max_retries: int = 2                     # on 429/5xx/timeout
    backoff_base: float = 1.0                # seconds; exponential with jitter in fetcher
    respect_robots: bool = True
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 internship-lead-crawler/1.0"
    )
    proxy_url: str | None = None             # deliberately unused unless set

    # --- seeds ---
    seed_sources: tuple[str, ...] = ("project",)
    with_crtsh: bool = False
    with_commoncrawl: bool = False

    # --- intel modules + graph store (opt-in per run via CLI flags) ---
    use_graph: bool = True
    graph_name: str = "graph.db"
    intel_github: bool = False
    intel_registries: bool = False
    intel_dns: bool = False
    intel_hn: bool = False
    intel_archive: bool = False
    github_mode: str = "api"             # api | clone | both (clone = no API hammering)
    graph_expand_depth: int = 0          # 0 = deposit only, >0 = relationship walking
    graph_expand_cap: int = 40           # max new nodes per domain from expansion

    # --- extraction ---
    follow_priority_re: str = (
        r"(about|team|contact|career|legal|privacy|terms|manifesto|blog|"
        r"company|imprint|people|join|author|whitepaper|research)"
    )
    skip_path_prefixes: tuple[str, ...] = (
        "/cdn-cgi/", "/wp-admin/", "/wp-login", "/cart", "/checkout",
        "/login", "/signup", "/signin", "/sign-up", "/register", "/account",
        "/logout", "/search?", "/tag/", "/category/",
    )

    def out_path(self, name: str) -> Path:
        return self.out_dir / name

    def ensure_dirs(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)


# Localparts that mark a mailbox as a functional/generic inbox rather than
# a named person. Compared against the part before '@' (and before '+').
GENERIC_LOCALPARTS = frozenset({
    "info", "contact", "hello", "hi", "hey", "team", "office", "support",
    "help", "sales", "marketing", "careers", "jobs", "job", "hiring",
    "recruiting", "recruitment", "talent", "hr", "admin", "noreply",
    "no-reply", "donotreply", "webmaster", "postmaster", "abuse",
    "security", "privacy", "legal", "press", "media", "pr", "inquiries",
    "enquiries", "general", "hello+", "founders", "founding", "apply",
    "applications", "work", "join", "joinus", "hello-team", "crew",
    "dmarc-reports", "dmarc", "post", "mail", "email", "inbox",
    "customerservice", "customer-service", "service", "services",
    "billing", "accounts", "orders", "shop", "store",
    "policy", "policies", "terms", "website", "finance", "available",
    "maintained", "domains", "inquiries", "enquiry", "general", "office",
    "studio", "agency", "team-mail", "hello-team",
    "agent", "engineering", "getintouch", "get-in-touch", "live", "program",
    "programme", "strategies", "strategy", "more", "authenticity",
})

# Domains that appear in demo/placeholder content. Addresses at these are
# never filed as real leads.
PLACEHOLDER_DOMAINS = frozenset({
    "example.com", "example.org", "example.net", "example.edu",
    "acme.com", "acme.org", "acme.inc", "domain.com", "yourdomain.com",
    "company.com", "test.com", "localhost",
})

# Freemail domains: a personal address here can still be a real person's
# mailbox (founders use Gmail), so they are classified "personal_freemail"
# rather than third-party.
FREEMAIL_DOMAINS = frozenset({
    "gmail.com", "googlemail.com", "icloud.com", "me.com", "protonmail.com",
    "proton.me", "outlook.com", "hotmail.com", "yahoo.com", "aol.com",
})


def load_config_from_env() -> CrawlConfig:
    """Build a config, letting a few env vars override for ops convenience."""
    cfg = CrawlConfig()
    if v := os.environ.get("CRAWLER_WORKERS"):
        try:
            cfg.workers = max(1, int(v))
        except ValueError:
            pass
    if v := os.environ.get("CRAWLER_OUT_DIR"):
        cfg.out_dir = Path(v)
    if v := os.environ.get("CRAWLER_PROXY_URL"):
        cfg.proxy_url = v
    return cfg

# ======================================================================
# SECTION: core/models.py
# ======================================================================

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EmailHit(BaseModel):
    """One classified email found on a page."""

    model_config = ConfigDict(extra="ignore")

    email: str
    kind: str = "generic"        # personal | generic | personal_freemail | third_party | placeholder
    source: str = "text"         # text | mailto | cfemail | obfuscated
    context: str = ""


class FetchOutcome(BaseModel):
    """Normalised result of one HTTP fetch (fetcher -> engine)."""

    model_config = ConfigDict(extra="ignore")

    url: str
    ok: bool = False
    status: int | None = None
    final_url: str = ""
    content_type: str = ""
    truncated: bool = False
    attempts: int = 0
    error: str = ""


class PageRecord(BaseModel):
    """One results.jsonl line (append-only log)."""

    model_config = ConfigDict(extra="ignore")

    ts: float = 0.0
    domain: str = ""
    url: str = ""
    final_url: str = ""
    status: int | None = None
    depth: int = 0
    truncated: bool = False
    attempts: int = 0
    error: str | None = None
    title: str = ""
    emails: list[EmailHit] = Field(default_factory=list)
    links_enqueued: int = 0

    @field_validator("url", "domain", mode="before")
    @classmethod
    def _strip(cls, v):
        return str(v).strip() if v is not None else ""


class CrawlSettings(BaseModel):
    """Validated view over CrawlConfig values that cross layer boundaries.

    The engine still reads the dataclass config directly; this model is
    what `model_validate` runs over env/CLI-derived dicts before they
    become a config, so typos and out-of-range values fail at startup.
    """

    model_config = ConfigDict(extra="ignore")

    workers: int = Field(default=16, ge=1, le=256)
    max_pages_per_domain: int = Field(default=10, ge=1, le=500)
    max_depth: int = Field(default=2, ge=0, le=6)
    delay_seconds: float = Field(default=0.8, ge=0.0, le=60.0)
    domain_time_budget: int = Field(default=120, ge=10, le=3600)
    timeout_seconds: float = Field(default=25.0, gt=0, le=120.0)
    max_bytes: int = Field(default=2_000_000, ge=10_000, le=50_000_000)
    max_retries: int = Field(default=2, ge=0, le=8)
    respect_robots: bool = True
    out_dir: Path = Path("/root/projects/internship/leads/crawl-output")
    github_mode: str = Field(default="api", pattern="^(api|clone|both)$")
    graph_expand_depth: int = Field(default=0, ge=0, le=4)

    @field_validator("github_mode", mode="before")
    @classmethod
    def _lower_mode(cls, v):
        return str(v).lower().strip() if v is not None else v

# ======================================================================
# SECTION: fetch/robots.py
# ======================================================================

import logging
import threading
import time

log = logging.getLogger(__name__)

try:  # protego is the preferred parser (handles groups + crawl-delay)
    from protego import Protego
except Exception:  # pragma: no cover - protego is a hard dep in setup docs
    Protego = None  # type: ignore


class _SimpleRules:
    """Minimal fallback if protego is unavailable: *-group disallow prefixes."""

    def __init__(self, text: str) -> None:
        self.disallow: list[str] = []
        ua: str | None = None
        cur: list[str] = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            k, v = line.split(":", 1)
            k, v = k.strip().lower(), v.strip()
            if k == "user-agent":
                if ua in (None, "*"):
                    self.disallow.extend(cur)
                ua, cur = v.lower(), []
            elif k == "disallow" and v:
                cur.append(v)
        if ua in (None, "*"):
            self.disallow.extend(cur)

    def can_fetch(self, url: str, user_agent: str = "") -> bool:
        from urllib.parse import urlparse

        path = urlparse(url).path or "/"
        return not any(path.startswith(d) for d in self.disallow)

    def crawl_delay(self, url: str) -> float | None:
        return None


class RobotsCache:
    """Thread-safe per-origin robots cache with polite refetch."""

    def __init__(self, user_agent: str, ttl_seconds: int = 3600) -> None:
        self.user_agent = user_agent
        self.product = user_agent.split("/")[0].split()[-1] if user_agent else "*"
        self.ttl = ttl_seconds
        self._cache: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()

    def get(self, origin: str, fetcher):
        """origin like https://example.com — fetcher(url)->text or None."""
        with self._lock:
            hit = self._cache.get(origin)
            if hit and (time.time() - hit[0]) < self.ttl:
                return hit[1]
        text = None
        try:
            text = fetcher(f"{origin}/robots.txt")
        except Exception as e:  # noqa: BLE001 - robots failures must not kill crawls
            log.debug("robots fetch failed for %s: %s", origin, e)
        rules = self._parse(text or "")
        with self._lock:
            self._cache[origin] = (time.time(), rules)
        return rules

    def _parse(self, text: str):
        if Protego is not None:
            try:
                return Protego.parse(text)
            except Exception:
                pass
        return _SimpleRules(text)

    def can_fetch(self, origin: str, url: str, fetcher) -> bool:
        rules = self.get(origin, fetcher)
        try:
            return bool(rules.can_fetch(url, self.product))
        except Exception:
            try:
                return bool(rules.can_fetch(url, "*"))
            except Exception:
                return True

    def crawl_delay(self, origin: str, url: str, fetcher) -> float | None:
        rules = self.get(origin, fetcher)
        try:
            delay = rules.crawl_delay(url)
            return float(delay) if delay is not None else None
        except Exception:
            return None

# ======================================================================
# SECTION: parse/extract.py
# ======================================================================

import html as html_lib
import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlparse


try:
    from bs4 import BeautifulSoup
except Exception:  # pragma: no cover
    BeautifulSoup = None  # type: ignore

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_AT_FORMS = [
    (r"\s*[\[\(]\s*at\s*[\]\)]\s*", "@"),
    (r"\s*\{at\}\s*", "@"),
    (r"\s+at\s+(?=[A-Za-z0-9-]+\s*(\[|\(|\.)?\s*(com|org|net|io|dev|ai|co|edu|gov|info|biz)\b)", "@"),
    (r"(\w)\s*@\s*(\w)", r"\1@\2"),
]
_DOT_FORMS = [
    (r"\s*[\[\(]\s*dot\s*[\]\)]\s*", "."),
    (r"\s*\{dot\}\s*", "."),
]


def cf_decode(hexstr: str) -> str:
    """Decode a Cloudflare data-cfemail hex string (first byte = XOR key)."""
    try:
        raw = bytes.fromhex(hexstr.strip())
        return "".join(chr(b ^ raw[0]) for b in raw[1:])
    except Exception:
        return ""


def deobfuscate(text: str) -> str:
    """Normalise common obfuscated spellings back to name@domain.tld."""
    t = html_lib.unescape(text)
    for pat, repl in _AT_FORMS:
        t = re.sub(pat, repl, t, flags=re.I)
    for pat, repl in _DOT_FORMS:
        t = re.sub(pat, repl, t, flags=re.I)
    return t


@dataclass
class FoundEmail:
    email: str
    kind: str                      # personal | generic | personal_freemail | third_party | placeholder
    source: str                    # text | mailto | cfemail | obfuscated
    context: str = ""              # ±90 chars of surrounding text, whitespace-collapsed

    def to_dict(self) -> dict:
        return {"email": self.email, "kind": self.kind, "source": self.source, "context": self.context}


@dataclass
class PageExtraction:
    text: str = ""
    links: list[str] = field(default_factory=list)
    emails: list[FoundEmail] = field(default_factory=list)
    title: str = ""

    def emails_only(self) -> list[str]:
        return [e.email for e in self.emails]


def _classify(email: str, crawl_domain: str) -> str:
    local, _, domain = email.partition("@")
    domain = domain.lower().rstrip(".")
    local_base = local.lower().split("+")[0]
    if domain in PLACEHOLDER_DOMAINS or local_base in {"example", "test", "user", "admin@example"}:
        return "placeholder"
    bare = crawl_domain.lower().removeprefix("www.")
    host_only = bare.split(":")[0]
    if domain == host_only or domain.endswith("." + host_only):
        return "generic" if local_base in GENERIC_LOCALPARTS else "personal"
    if domain in FREEMAIL_DOMAINS:
        # A named-person freemail is personal; a functional word is generic.
        return "generic" if local_base in GENERIC_LOCALPARTS else "personal_freemail"
    return "third_party"


def _context(text: str, needle: str, radius: int = 90) -> str:
    i = text.lower().find(needle.lower())
    if i < 0:
        return ""
    s = max(0, i - radius)
    e = min(len(text), i + len(needle) + radius)
    return re.sub(r"\s+", " ", text[s:e]).strip()


def extract_from_html(html_text: str, crawl_domain: str, base_url: str = "") -> PageExtraction:
    """Full extraction for one fetched page. Never raises on bad HTML."""
    out = PageExtraction()
    soup = None
    if BeautifulSoup is not None and html_text:
        try:
            soup = BeautifulSoup(html_text, "lxml")
        except Exception:
            try:
                soup = BeautifulSoup(html_text, "html.parser")
            except Exception:
                soup = None
    if soup is not None:
        out.title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
        text = soup.get_text(" ")
    else:
        text = re.sub(r"<[^>]+>", " ", html_text or "")
    text = re.sub(r"\s+", " ", text)
    out.text = text

    raw_hits: dict[str, str] = {}  # email(lower) -> first source seen
    def add(email: str, source: str) -> None:
        e = email.strip().strip(".,;:()[]<>\"'").lower()
        if EMAIL_RE.fullmatch(e) and e not in raw_hits:
            raw_hits[e] = source

    for e in EMAIL_RE.findall(text):
        add(e, "text")
    for e in EMAIL_RE.findall(deobfuscate(text)):
        add(e, "obfuscated")

    if soup is not None:
        from urllib.parse import urljoin

        for a in soup.select("a[href]"):
            href = (a.get("href") or "").strip()
            if href.lower().startswith("mailto:"):
                for e in EMAIL_RE.findall(unquote(href[7:])):
                    add(e, "mailto")
            elif href and not href.startswith(("#", "javascript:", "data:", "tel:")):
                out.links.append(urljoin(base_url, href))
        for el in soup.select("[data-cfemail]"):
            decoded = cf_decode(el.get("data-cfemail") or "")
            if "@" in decoded:
                add(decoded, "cfemail")

    for email, source in raw_hits.items():
        out.emails.append(FoundEmail(
            email=email,
            kind=_classify(email, crawl_domain),
            source=source,
            context=_context(text, email),
        ))
    out.emails.sort(key=lambda x: (x.kind, x.email))
    return out


def registrable_match(email_domain: str, crawl_domain: str) -> bool:
    """True if email_domain is crawl_domain or a subdomain of it."""
    d = email_domain.lower().split(":")[0].removeprefix("www.")
    c = crawl_domain.lower().split(":")[0].removeprefix("www.")
    return d == c or d.endswith("." + c)

# ======================================================================
# SECTION: fetch/fetcher.py
# ======================================================================

import logging
import random
import threading
import time
from dataclasses import dataclass, field

import httpx

log = logging.getLogger(__name__)

_local = threading.local()
RETRY_STATUSES = {429, 502, 503, 504}


@dataclass
class FetchResult:
    url: str
    ok: bool = False
    status: int | None = None
    final_url: str = ""
    content_type: str = ""
    text: str = ""
    truncated: bool = False
    attempts: int = 0
    error: str = ""
    headers: dict = field(default_factory=dict)


class Fetcher:
    def __init__(self, cfg):
        self.cfg = cfg

    def _client(self) -> httpx.Client:
        client = getattr(_local, "client", None)
        if client is None:
            limits = httpx.Limits(max_connections=2, max_keepalive_connections=1)
            timeout = httpx.Timeout(
                connect=min(10.0, self.cfg.timeout_seconds),
                read=self.cfg.timeout_seconds,
                write=10.0,
                pool=5.0,
            )
            kwargs = dict(
                limits=limits,
                timeout=timeout,
                follow_redirects=True,
                max_redirects=6,
                headers={"User-Agent": self.cfg.user_agent, "Accept-Language": "en-US,en;q=0.9"},
            )
            if self.cfg.proxy_url:
                kwargs["proxy"] = self.cfg.proxy_url
            client = httpx.Client(**kwargs)
            _local.client = client
        return client

    @staticmethod
    def _retry_delay(resp, attempt: int, base: float) -> float:
        ra = None
        if resp is not None:
            ra = resp.headers.get("Retry-After")
        if ra:
            try:
                return min(float(ra), 20.0)
            except ValueError:
                pass
        return min(base * (2 ** attempt) + random.uniform(0, 0.6), 20.0)

    def fetch(self, url: str) -> FetchResult:
        res = FetchResult(url=url)
        client = self._client()
        last_exc: Exception | None = None
        for attempt in range(self.cfg.max_retries + 1):
            res.attempts = attempt + 1
            try:
                with client.stream("GET", url) as resp:
                    res.status = resp.status_code
                    res.final_url = str(resp.url)
                    res.content_type = resp.headers.get("Content-Type", "")
                    res.headers = dict(resp.headers)
                    if resp.status_code in RETRY_STATUSES and attempt < self.cfg.max_retries:
                        delay = self._retry_delay(resp, attempt, self.cfg.backoff_base)
                        log.info("FALLBACK retry %s status=%s in %.1fs (attempt %d)", url, resp.status_code, delay, attempt + 1)
                        time.sleep(delay)
                        continue
                    body = bytearray()
                    for chunk in resp.iter_bytes():
                        body.extend(chunk)
                        if len(body) > self.cfg.max_bytes:
                            res.truncated = True
                            break
                    res.ok = 200 <= resp.status_code < 300
                    if res.ok or resp.status_code == 404:
                        res.text = bytes(body).decode("utf-8", "ignore")
                    return res
            except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as e:
                last_exc = e
                if attempt < self.cfg.max_retries:
                    delay = self._retry_delay(None, attempt, self.cfg.backoff_base)
                    log.info("FALLBACK retry %s exc=%s in %.1fs (attempt %d)", url, type(e).__name__, delay, attempt + 1)
                    time.sleep(delay)
                    continue
            except Exception as e:  # noqa: BLE001 - record and move on
                last_exc = e
                break
        res.error = f"{type(last_exc).__name__}: {last_exc}" if last_exc else f"http {res.status}"
        return res

    def fetch_text(self, url: str) -> str | None:
        """Convenience for robots.txt / sitemap fetches."""
        r = self.fetch(url)
        return r.text if r.ok else None

# ======================================================================
# SECTION: store/frontier.py
# ======================================================================

import hashlib
import sqlite3
import threading
import time
from pathlib import Path


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8", "ignore")).hexdigest()[:24]


class Frontier:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()
        self._conn.commit()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS domains (
                domain TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending',   -- pending|done|failed
                pages INTEGER NOT NULL DEFAULT 0,
                emails_found INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS visited (
                url_hash TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                domain TEXT NOT NULL,
                status INTEGER,
                fetched_at REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_visited_domain ON visited(domain);
            """
        )

    # -- domains ---------------------------------------------------------
    def register_domains(self, domains) -> int:
        """Insert pending domains; returns count newly added."""
        now = time.time()
        added = 0
        with self._lock:
            for d in domains:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO domains(domain, status, updated_at) VALUES (?, 'pending', ?)",
                    (d, now),
                )
                added += cur.rowcount
            self._conn.commit()
        return added

    def pending_domains(self, limit: int | None = None) -> list[str]:
        q = "SELECT domain FROM domains WHERE status != 'done' ORDER BY updated_at, domain"
        if limit:
            q += f" LIMIT {int(limit)}"
        with self._lock:
            return [r[0] for r in self._conn.execute(q).fetchall()]

    def is_done(self, domain: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT status FROM domains WHERE domain = ?", (domain,)
            ).fetchone()
        return bool(row and row[0] == "done")

    def finish_domain(self, domain: str, pages: int, emails_found: int, ok: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE domains SET status=?, pages=?, emails_found=?, updated_at=? WHERE domain=?",
                ("done" if ok else "failed", pages, emails_found, time.time(), domain),
            )
            self._conn.commit()

    # -- urls ------------------------------------------------------------
    def seen(self, url: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM visited WHERE url_hash = ?", (url_hash(url),)
            ).fetchone()
        return row is not None

    def record_page(self, url: str, domain: str, status: int | None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO visited(url_hash, url, domain, status, fetched_at) VALUES (?,?,?,?,?)",
                (url_hash(url), url, domain, status, time.time()),
            )
            self._conn.commit()

    def stats(self) -> dict:
        with self._lock:
            d = self._conn.execute(
                "SELECT status, COUNT(*) FROM domains GROUP BY status"
            ).fetchall()
            v = self._conn.execute("SELECT COUNT(*) FROM visited").fetchone()[0]
        return {"domains_by_status": dict(d), "visited_urls": v}

    def close(self) -> None:
        with self._lock:
            self._conn.close()

# ======================================================================
# SECTION: store/graphdb.py
# ======================================================================

import json
import sqlite3
import threading
import time
from pathlib import Path


def _norm_label(kind: str, label: str) -> str:
    lab = label.strip()
    if kind in ("email", "domain"):
        lab = lab.lower()
    if kind == "domain":
        lab = lab.removeprefix("www.").rstrip("/")
    if kind == "account":
        lab = lab.lstrip("@").lower()
    return lab


class GraphDB:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS nodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                label TEXT NOT NULL,
                props TEXT NOT NULL DEFAULT '{}',
                first_seen REAL NOT NULL,
                last_seen REAL NOT NULL,
                UNIQUE(kind, label)
            );
            CREATE TABLE IF NOT EXISTS edges (
                src INTEGER NOT NULL,
                dst INTEGER NOT NULL,
                rel TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT '',
                ts REAL NOT NULL,
                UNIQUE(src, dst, rel)
            );
            CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src, rel);
            CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst, rel);
            CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind);
            """
        )
        self._conn.commit()

    # -- nodes ------------------------------------------------------------
    def upsert_node(self, kind: str, label: str, props: dict | None = None) -> int:
        lab = _norm_label(kind, label)
        now = time.time()
        with self._lock:
            row = self._conn.execute(
                "SELECT id, props FROM nodes WHERE kind=? AND label=?", (kind, lab)
            ).fetchone()
            if row is None:
                cur = self._conn.execute(
                    "INSERT INTO nodes(kind, label, props, first_seen, last_seen) VALUES (?,?,?,?,?)",
                    (kind, lab, json.dumps(props or {}), now, now),
                )
                self._conn.commit()
                return int(cur.lastrowid)
            node_id, old_props = row
            merged = {**json.loads(old_props or "{}"), **(props or {})}
            self._conn.execute(
                "UPDATE nodes SET props=?, last_seen=? WHERE id=?",
                (json.dumps(merged), now, node_id),
            )
            self._conn.commit()
            return int(node_id)

    def node_id(self, kind: str, label: str) -> int | None:
        lab = _norm_label(kind, label)
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM nodes WHERE kind=? AND label=?", (kind, lab)
            ).fetchone()
        return int(row[0]) if row else None

    def node(self, node_id: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, kind, label, props FROM nodes WHERE id=?", (node_id,)
            ).fetchone()
        if not row:
            return None
        return {"id": row[0], "kind": row[1], "label": row[2], "props": json.loads(row[3] or "{}")}

    # -- edges ------------------------------------------------------------
    def add_edge(self, src_kind: str, src_label: str, rel: str,
                 dst_kind: str, dst_label: str, source: str = "") -> tuple[int, int]:
        s = self.upsert_node(src_kind, src_label)
        d = self.upsert_node(dst_kind, dst_label)
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO edges(src, dst, rel, source, ts) VALUES (?,?,?,?,?)",
                (s, d, rel, source, time.time()),
            )
            self._conn.commit()
        return s, d

    def neighbors(self, node_id: int, rel: str | None = None, direction: str = "out") -> list[dict]:
        """Neighbour nodes via outgoing (out), incoming (in), or both edges."""
        q = (
            "SELECT n.id, n.kind, n.label, n.props, e.rel FROM edges e "
            "JOIN nodes n ON n.id = e.dst WHERE e.src = ?"
        )
        params: list = [node_id]
        if rel:
            q += " AND e.rel = ?"; params.append(rel)
        rows = []
        with self._lock:
            if direction in ("out", "both"):
                rows += self._conn.execute(q, params).fetchall()
            if direction in ("in", "both"):
                q2 = q.replace("e.src = ?", "e.dst = ?").replace("n.id = e.dst", "n.id = e.src")
                rows += self._conn.execute(q2, params).fetchall()
        return [{"id": r[0], "kind": r[1], "label": r[2], "props": json.loads(r[3] or "{}"), "rel": r[4]} for r in rows]

    # -- convenience queries ------------------------------------------------
    def emails_for_domain(self, domain: str) -> list[dict]:
        """Email nodes whose domain part matches (exact or subdomain)."""
        dom = _norm_label("domain", domain)
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, label, props FROM nodes WHERE kind='email'"
            ).fetchall()
        out = []
        for nid, label, props in rows:
            host = label.partition("@")[2]
            if host == dom or host.endswith("." + dom):
                out.append({"id": nid, "email": label, "props": json.loads(props or "{}")})
        return out

    def people_for_domain(self, domain: str) -> list[dict]:
        """People linked (any rel, either direction) to the domain/company nodes."""
        did = self.node_id("domain", domain)
        people = {}
        for start in {did, self.node_id("company", domain)} - {None}:
            for nb in self.neighbors(start, direction="both"):
                if nb["kind"] == "person":
                    people[nb["id"]] = nb
        return list(people.values())

    def stats(self) -> dict:
        with self._lock:
            nodes = self._conn.execute("SELECT kind, COUNT(*) FROM nodes GROUP BY kind").fetchall()
            edges = self._conn.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        return {"nodes_by_kind": dict(nodes), "edges": edges}

    def close(self) -> None:
        with self._lock:
            self._conn.close()

# ======================================================================
# SECTION: fetch/sitemap.py
# ======================================================================

import logging
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

log = logging.getLogger(__name__)

_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_sitemap_text(text: str) -> tuple[list[str], list[str]]:
    """Return (page_urls, child_sitemap_urls) for one sitemap document."""
    pages: list[str] = []
    children: list[str] = []
    if not text:
        return pages, children
    try:
        root = ET.fromstring(text.encode("utf-8", "ignore"))
    except Exception:
        return pages, children
    kind = _localname(root.tag)
    for el in root.iter():
        if _localname(el.tag) == "loc" and el.text:
            loc = el.text.strip()
            if kind == "sitemapindex":
                children.append(loc)
            else:
                pages.append(loc)
    return pages, children


def discover_sitemap_urls(origin: str, fetch_text, max_children: int = 12, max_total: int = 400) -> list[str]:
    """Fetch <origin>/sitemap.xml, recurse one level into indexes.

    Returns URLs on the same origin only.
    """
    origin = origin.rstrip("/")
    text = fetch_text(f"{origin}/sitemap.xml")
    if not text:
        return []
    pages, children = parse_sitemap_text(text)
    host = urlparse(origin).netloc
    out = [u for u in pages if urlparse(u).netloc == host]
    for child in children[:max_children]:
        if len(out) >= max_total:
            break
        try:
            sub = fetch_text(child)
        except Exception:
            continue
        sub_pages, _ = parse_sitemap_text(sub or "")
        out.extend(u for u in sub_pages if urlparse(u).netloc == host)
    return out[:max_total]

# ======================================================================
# SECTION: intel/seeds.py
# ======================================================================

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


def discovered_domains(root: Path) -> set[str]:
    """Domains appended by discover_domains.py (leads/discovered-domains.tsv)."""
    tsv = root / "leads" / "discovered-domains.tsv"
    out: set[str] = set()
    if tsv.exists():
        for line in tsv.read_text(errors="ignore").splitlines():
            if line.strip():
                out.add(_registrable(line.split("\t")[0].strip()))
    return out


def project_domains(root: Path, include_hn: bool = True) -> list[str]:
    domains = domains_from_markdown_tables(root)
    if include_hn:
        domains |= domains_from_hn_emails(root)
    domains |= discovered_domains(root)
    return sorted(domains)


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


def commoncrawl_latest_index() -> str | None:
    try:
        coll = _get_json("https://index.commoncrawl.org/collinfo.json", timeout=30)
        return coll[0]["id"] if coll else None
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

# ======================================================================
# SECTION: intel/github.py
# ======================================================================

import json
import logging
import re
import time
import urllib.request

log = logging.getLogger(__name__)


def _api(path: str, timeout: int = 20):
    req = urllib.request.Request(
        f"https://api.github.com{path}",
        headers={"User-Agent": "lead-research-crawler", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _person_from_user(graph, user: dict, source: str) -> str | None:
    login = user.get("login")
    if not login:
        return None
    name = user.get("name") or login
    pid = graph.upsert_node("person", name, {"github_login": login})
    graph.add_edge("person", name, "has_account", "account", f"github:{login}", source)
    email = user.get("email")
    if email:
        graph.add_edge("person", name, "has_email", "email", email, source)
    company = (user.get("company") or "").lstrip("@").strip()
    if company:
        graph.add_edge("person", name, "works_at", "company", company, source)
    blog = user.get("blog") or ""
    if blog.startswith("http"):
        from urllib.parse import urlparse
        host = urlparse(blog).netloc
        if host:
            graph.add_edge("account", f"github:{login}", "blog_on", "domain", host, source)
    return name


def collect_repo(graph, owner: str, repo: str, source: str = "",
                 commit_pages: int = 2, contributors_limit: int = 30,
                 delay: float = 0.4) -> dict:
    """Deposit repo, contributors, and commit-author emails. Returns stats."""
    stats = {"repo": f"{owner}/{repo}", "contributors": 0, "commit_emails": 0, "errors": []}
    repo_label = f"github:{owner}/{repo}"
    graph.upsert_node("repo", repo_label, {"owner": owner, "name": repo})
    graph.add_edge("account", f"github:{owner}", "has_repo", "repo", repo_label, source)

    # contributors → people
    try:
        contribs = _api(f"/repos/{owner}/{repo}/contributors?per_page={contributors_limit}")
        time.sleep(delay)
        for c in contribs if isinstance(contribs, list) else []:
            login = c.get("login")
            if not login:
                continue
            person = _person_from_user(graph, {"login": login, "name": c.get("login")}, source or f"https://github.com/{owner}/{repo}/graphs/contributors")
            if person:
                graph.add_edge("person", person, "contributor_to", "repo", repo_label, source)
                stats["contributors"] += 1
                # profile enrichment bounded: unauthenticated API is ~60 req/hr per IP
                if stats["contributors"] <= 8:
                    try:
                        profile = _api(f"/users/{login}")
                        time.sleep(delay)
                        _person_from_user(graph, profile, source)
                    except Exception as e:  # noqa: BLE001 - profile fetch is best-effort (rate limits)
                        stats["errors"].append(f"user {login}: {type(e).__name__}")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"contributors: {type(e).__name__}: {e}")

    # commit authors → emails (the buried-address route)
    seen: set[tuple[str, str]] = set()
    for page in range(1, commit_pages + 1):
        try:
            commits = _api(f"/repos/{owner}/{repo}/commits?per_page=100&page={page}")
            time.sleep(delay)
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"commits p{page}: {type(e).__name__}")
            break
        if not isinstance(commits, list) or not commits:
            break
        for c in commits:
            author = ((c.get("commit") or {}).get("author") or {})
            email = (author.get("email") or "").lower()
            name = author.get("name") or ""
            if not email or "noreply.github.com" in email:
                continue
            key = (name, email)
            if key in seen:
                continue
            seen.add(key)
            person_name = name or c.get("author", {}).get("login", email)
            graph.add_edge("person", person_name, "authored_commit", "repo", repo_label,
                           f"https://github.com/{owner}/{repo}/commit/{c.get('sha','')}")
            graph.add_edge("person", person_name, "has_email", "email", email,
                           f"https://github.com/{owner}/{repo}/commit/{c.get('sha','')}")
            stats["commit_emails"] += 1
    return stats


def collect_org(graph, org: str, source: str = "", max_repos: int = 10,
                commit_pages: int = 2, delay: float = 0.4) -> dict:
    """Deposit org, its top repos (by stars), each repo's people/emails."""
    stats = {"org": org, "repos": [], "errors": []}
    graph.upsert_node("account", f"github:{org}", {"platform": "github", "role": "org"})
    try:
        repos = _api(f"/orgs/{org}/repos?per_page=30&sort=pushed")
        time.sleep(delay)
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"org repos: {type(e).__name__}: {e}")
        return stats
    repos = sorted(repos if isinstance(repos, list) else [], key=lambda r: -(r.get("stargazers_count") or 0))
    for r in repos[:max_repos]:
        name = r.get("name")
        if not name:
            continue
        st = collect_repo(graph, org, name, source=source or f"https://github.com/{org}",
                          commit_pages=commit_pages, delay=delay)
        stats["repos"].append(st)
    return stats


def collect_user(graph, login: str, source: str = "") -> dict:
    """Single user: profile → person/company/email/blog edges."""
    try:
        profile = _api(f"/users/{login}")
    except Exception as e:  # noqa: BLE001
        return {"login": login, "error": type(e).__name__}
    _person_from_user(graph, profile, source or f"https://github.com/{login}")
    return {"login": login, "ok": True}


def _git_log_authors(path, timeout: int = 180):
    """(author_name, author_email) -> commit count, from local git history."""
    import subprocess
    from collections import Counter

    out = subprocess.run(
        ["git", "-C", str(path), "log", "--all", "--format=%an%x1f%ae"],
        capture_output=True, text=True, timeout=timeout, check=False)
    counts: Counter = Counter()
    for line in (out.stdout or "").splitlines():
        if "\x1f" not in line:
            continue
        name, email = line.split("\x1f", 1)
        counts[(name.strip(), email.strip().lower())] += 1
    return counts


def _git_header_grep(path, timeout: int = 180):
    """Emails in file headers/comments at HEAD (Copyright/author lines)."""
    import subprocess

    pat = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    out = subprocess.run(
        ["git", "-C", str(path), "grep", "-I", "-E", "-o", pat, "HEAD"],
        capture_output=True, text=True, timeout=timeout, check=False)
    hits = []
    for line in (out.stdout or "").splitlines()[:5000]:
        # git grep -o format: <path>:<match>  (path may contain ':' rarely; take last field)
        if ":" not in line:
            continue
        fpath, _, email = line.rpartition(":")
        hits.append((fpath, email.strip().lower()))
    return hits


def collect_local_repo(graph, path, label: str, source: str = "", header_sweep: bool = False) -> dict:
    """Mine a LOCAL git checkout: commit authors + optional header sweep.

    No GitHub API calls at all — this is the clone-first route that
    avoids hammering the unauthenticated API quota. Full history is
    scanned, so older personal addresses buried under name variants
    (the suchintansingh@ / sammy.sidhu@ pattern) are found too.
    """
    stats = {"repo": label, "commit_emails": 0, "header_emails": 0, "errors": []}
    graph.upsert_node("repo", label, {})
    try:
        authors = _git_log_authors(path)
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"git log: {type(e).__name__}")
        return stats
    for (name, email), n in authors.items():
        if not email or "noreply.github.com" in email:
            continue
        person = name or email.split("@")[0]
        graph.add_edge("person", person, "authored_commit", "repo", label, source or str(path))
        graph.add_edge("person", person, "has_email", "email", email, source or str(path))
        stats["commit_emails"] += 1
    if header_sweep:
        try:
            for fpath, email in _git_header_grep(path):
                if "noreply.github.com" in email:
                    continue
                graph.add_edge("repo", label, "contains_email", "email", email, f"{label}:{fpath}")
                stats["header_emails"] += 1
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"header grep: {type(e).__name__}")
    return stats


def collect_repo_clone(graph, owner: str, repo: str, cleanup: bool = True,
                       header_sweep: bool = False) -> dict:
    """Clone one public repo (blobless for log mining) and mine it locally."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    label = f"github:{owner}/{repo}"
    base = Path(tempfile.mkdtemp(prefix=f"ghclone-{owner}-{repo}-"))
    dest = base / repo
    try:
        args = ["git", "clone", "-q"]
        if header_sweep:
            args += ["--depth", "1"]            # need blobs for grep
        else:
            args += ["--filter=blob:none", "--no-checkout"]  # log mining only, tiny
        args += [f"https://github.com/{owner}/{repo}.git", str(dest)]
        r = subprocess.run(args, capture_output=True, text=True, timeout=300, check=False)
        if r.returncode != 0:
            return {"repo": label, "errors": [f"clone failed rc={r.returncode} {(r.stderr or '')[:160]}"]}
        return collect_local_repo(graph, dest, label, source=f"https://github.com/{owner}/{repo}",
                                  header_sweep=header_sweep)
    finally:
        if cleanup:
            shutil.rmtree(base, ignore_errors=True)


def collect_org_clone(graph, org: str, max_repos: int = 5, cleanup: bool = True,
                      header_sweep: bool = False) -> dict:
    """ONE GitHub API call (repo listing), then clone-mining per repo.

    This is the anti-hammering path: commit emails come from local
    `git log`, never from per-commit API calls.
    """
    stats = {"org": org, "repos": [], "errors": []}
    graph.upsert_node("account", f"github:{org}", {"platform": "github", "role": "org"})
    try:
        repos = _api(f"/users/{org}/repos?per_page=100&sort=pushed")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"repo list: {type(e).__name__}")
        return stats
    repos = sorted(repos if isinstance(repos, list) else [], key=lambda r: -(r.get("stargazers_count") or 0))
    for r in repos[:max_repos]:
        name = r.get("name")
        if name:
            stats["repos"].append(collect_repo_clone(graph, org, name, cleanup=cleanup,
                                                      header_sweep=header_sweep))
    return stats


def account_type(login: str) -> str | None:
    """GitHub account type ('Organization' | 'User' | None on API failure)."""
    try:
        return _api(f"/users/{login}").get("type")
    except Exception:  # noqa: BLE001
        return None


def is_org(login: str) -> bool:
    return account_type(login) == "Organization"


def collect_org_mode(graph, org: str, mode: str = "api", **kwargs) -> dict:
    """Dispatch by mode: 'api' | 'clone' | 'both'. Both deposit into one graph."""
    out: dict = {"org": org, "mode": mode}
    if mode in ("api", "both"):
        out["api"] = collect_org(graph, org, **{k: v for k, v in kwargs.items()
                                                if k in ("max_repos", "commit_pages", "delay")})
    if mode in ("clone", "both"):
        out["clone"] = collect_org_clone(graph, org, **{k: v for k, v in kwargs.items()
                                                        if k in ("max_repos", "cleanup", "header_sweep")})
    return out


def orgs_from_links(links: list[str]) -> list[str]:
    """GitHub org logins mentioned in a page's outbound links."""
    out = []
    for h in links or []:
        m = re.match(r"https?://github\.com/([A-Za-z0-9_.-]+)/?", h or "")
        if m and m.group(1).lower() not in {"login", "signup", "features", "topics", "search", "orgs", "users"}:
            if m.group(1) not in out:
                out.append(m.group(1))
    return out

# ======================================================================
# SECTION: intel/registries.py
# ======================================================================

import json
import logging
import re
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _get(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _deposit_maintainer(graph, name: str, email: str, pkg_label: str, source: str) -> None:
    email = email.strip().lower()
    if not _EMAIL_RE.fullmatch(email):
        return
    person = name.strip() if name and name.strip() else email.split("@")[0]
    graph.add_edge("person", person, "has_email", "email", email, source)
    graph.add_edge("person", person, "maintainer_of", "repo", pkg_label, source)


def npm_search(graph, query: str, size: int = 10) -> dict:
    """Search npm by text; deposit maintainers of the top packages."""
    stats = {"query": query, "packages": 0, "maintainers": 0, "errors": []}
    try:
        data = _get("https://registry.npmjs.org/-/v1/search?"
                    + urllib.parse.urlencode({"text": query, "size": size}))
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(type(e).__name__)
        return stats
    for obj in data.get("objects", [])[:size]:
        pkg = obj.get("package", {})
        name = pkg.get("name")
        if not name:
            continue
        label = f"npm:{name}"
        graph.upsert_node("repo", label, {"registry": "npm", "name": name,
                                          "homepage": pkg.get("links", {}).get("npm", "")})
        stats["packages"] += 1
        for m in pkg.get("maintainers", []) or []:
            email = m.get("email") or ""
            if email:
                _deposit_maintainer(graph, m.get("name") or "", email, label,
                                    f"https://www.npmjs.com/package/{name}")
                stats["maintainers"] += 1
    return stats


def pypi_project(graph, project: str) -> dict:
    """Deposit maintainers from PyPI JSON metadata for one project."""
    stats = {"project": project, "maintainers": 0, "errors": []}
    try:
        data = _get(f"https://pypi.org/pypi/{urllib.parse.quote(project)}/json")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(type(e).__name__)
        return stats
    info = data.get("info", {}) or {}
    label = f"pypi:{project}"
    graph.upsert_node("repo", label, {"registry": "pypi", "name": project,
                                      "homepage": info.get("home_page") or info.get("project_url") or ""})
    seen: set[str] = set()
    for field in ("maintainer_email", "author_email"):
        raw = info.get(field) or ""
        for name, email in re.findall(r"([^<>]+)<([^>]+)>", raw) or [(None, raw)]:
            for e in _EMAIL_RE.findall(email or ""):
                if e.lower() in seen:
                    continue
                seen.add(e.lower())
                _deposit_maintainer(graph, (name or "").strip(), e, label,
                                    f"https://pypi.org/project/{project}/")
                stats["maintainers"] += 1
    return stats


def collect_for_domain(graph, domain: str, package_hints: list[str] | None = None) -> dict:
    """npm search by domain/company token + PyPI for hinted project names."""
    stats = {"domain": domain, "npm": [], "pypi": []}
    token = domain.split(".")[0]
    stats["npm"].append(npm_search(graph, token))
    for proj in (package_hints or []):
        # hint may be "npm:<name>" or "pypi:<name>" or a bare project name
        if proj.startswith("pypi:"):
            stats["pypi"].append(pypi_project(graph, proj[5:]))
        elif proj.startswith("npm:"):
            stats["npm"].append(npm_search(graph, proj[4:]))
        else:
            stats["pypi"].append(pypi_project(graph, proj))
    return stats

# ======================================================================
# SECTION: intel/dns.py
# ======================================================================

import json
import re
import urllib.parse
import urllib.request

_MAILTO_RE = re.compile(r"mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})", re.I)


def _resolve(name: str, rtype: str, timeout: int = 20) -> list[str]:
    url = "https://dns.google/resolve?" + urllib.parse.urlencode({"name": name, "type": rtype})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return [a.get("data", "") for a in data.get("Answer", [])]


def collect_domain(graph, domain: str) -> dict:
    """Deposit domain node, DMARC report mailboxes, MX providers."""
    stats = {"domain": domain, "dmarc_rua": [], "dmarc_ruf": [], "mx": [], "errors": []}
    graph.upsert_node("domain", domain, {})
    # DMARC on _dmarc.<domain>
    try:
        for txt in _resolve(f"_dmarc.{domain}", "TXT"):
            for kind in ("rua", "ruf"):
                m = re.search(rf"{kind}=mailto:([^;\s]+)", txt, re.I)
                if m:
                    stats[f"dmarc_{kind}"].append(m.group(1).lower())
            for em in _MAILTO_RE.findall(txt):
                graph.add_edge("domain", domain, "dmarc_reports_to", "email", em,
                               f"https://dns.google/resolve?name=_dmarc.{domain}&type=TXT")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"dmarc: {type(e).__name__}")
    # MX hosts (provider intel as domain nodes)
    try:
        for mx in _resolve(domain, "MX"):
            host = mx.split()[-1].rstrip(".") if mx.split() else ""
            if host:
                stats["mx"].append(host)
                graph.add_edge("domain", domain, "mail_hosted_by", "domain", host,
                               f"https://dns.google/resolve?name={domain}&type=MX")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"mx: {type(e).__name__}")
    return stats

# ======================================================================
# SECTION: intel/hn.py
# ======================================================================

import json
import re
import urllib.parse
import urllib.request

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _search(query: str, tags: str = "comment", hits: int = 40, timeout: int = 25) -> list[dict]:
    url = "https://hn.algolia.com/api/v1/search_by_date?" + urllib.parse.urlencode(
        {"query": query, "tags": tags, "hitsPerPage": hits})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r).get("hits", [])


def _deposit_hits(graph, hits: list[dict], source_label: str) -> dict:
    stats = {"hits": len(hits), "emails": 0, "errors": []}
    for h in hits:
        author = h.get("author") or "unknown"
        body = re.sub(r"<[^>]+>", " ", (h.get("comment_text") or "") + " " + (h.get("story_text") or ""))
        src = f"https://news.ycombinator.com/item?id={h.get('objectID','')}"
        graph.upsert_node("account", f"hn:{author}", {"platform": "hackernews"})
        for em in sorted(set(_EMAIL_RE.findall(body))):
            graph.add_edge("account", f"hn:{author}", "has_email", "email", em.lower(), src)
            stats["emails"] += 1
    return stats


def search_by_name(graph, name: str, hits: int = 40) -> dict:
    try:
        return {**_deposit_hits(graph, _search(name, hits=hits), name), "query": name}
    except Exception as e:  # noqa: BLE001
        return {"query": name, "emails": 0, "errors": [type(e).__name__]}


def search_by_domain(graph, domain: str, hits: int = 40) -> dict:
    q = f"@{domain}"
    try:
        return {**_deposit_hits(graph, _search(q, hits=hits), q), "query": q}
    except Exception as e:  # noqa: BLE001
        return {"query": q, "emails": 0, "errors": [type(e).__name__]}


def search_by_username(graph, username: str, hits: int = 40) -> dict:
    q = username
    try:
        found = _search(q, tags=f"comment,author_{username}", hits=hits)
        if not found:
            found = _search(q, tags="comment", hits=hits)
        return {**_deposit_hits(graph, found, q), "query": q}
    except Exception as e:  # noqa: BLE001
        return {"query": q, "emails": 0, "errors": [type(e).__name__]}

# ======================================================================
# SECTION: intel/archive.py
# ======================================================================

import json
import logging
import urllib.parse
import urllib.request


log = logging.getLogger(__name__)


def wayback_snapshots(domain: str, limit: int = 40, timeout: int = 30) -> dict:
    """CDX listing for a domain. Returns {snapshots:[{ts,url}], errors:[]}."""
    out = {"domain": domain, "snapshots": [], "errors": []}
    url = ("https://web.archive.org/cdx/search/cdx?"
           + urllib.parse.urlencode({"url": f"{domain}/*", "output": "json",
                                     "limit": limit, "filter": "mimetype:text/html",
                                     "collapse": "urlkey"}))
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            rows = json.load(r)
    except Exception as e:  # noqa: BLE001 - 503/429/timeout are expected sometimes
        out["errors"].append(f"cdx: {type(e).__name__}")
        return out
    if len(rows) > 1:
        header = rows[0]
        ti, ui = header.index("timestamp"), header.index("original")
        for row in rows[1:]:
            out["snapshots"].append({"ts": row[ti], "url": row[ui]})
    return out


def collect(graph, domain: str, include_commoncrawl: bool = True) -> dict:
    """Deposit archived page nodes for a domain (Wayback + Common Crawl)."""
    stats = {"domain": domain, "wayback": 0, "commoncrawl": 0, "errors": []}
    graph.upsert_node("domain", domain, {})
    wb = wayback_snapshots(domain)
    stats["errors"] += wb["errors"]
    for snap in wb["snapshots"]:
        graph.add_edge("domain", domain, "archived_at", "page", snap["url"],
                       f"web.archive.org/web/{snap['ts']}")
        stats["wayback"] += 1
    if include_commoncrawl:
        try:
            for u in seedlib.commoncrawl_seed_urls(domain, limit=40):
                graph.add_edge("domain", domain, "archived_at", "page", u,
                               "index.commoncrawl.org")
                stats["commoncrawl"] += 1
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"commoncrawl: {type(e).__name__}")
    return stats

# ======================================================================
# SECTION: intel/graphwalk.py
# ======================================================================

import logging

log = logging.getLogger(__name__)


def expand(graph, seed_labels: list[tuple[str, str]], depth: int = 2, cap: int = 40) -> dict:
    """BFS from (kind,label) seeds. Returns hint lists + visited count."""
    visited: set[int] = set()
    frontier: list[int] = []
    for kind, label in seed_labels:
        nid = graph.node_id(kind, label)
        if nid is not None and nid not in visited:
            visited.add(nid)
            frontier.append(nid)
        if kind == "domain":
            # entry point: every email node at this domain joins the frontier
            for e in graph.emails_for_domain(label):
                if e["id"] not in visited:
                    visited.add(e["id"])
                    frontier.append(e["id"])

    github_orgs: set[str] = set()
    domains: set[str] = set()
    people: set[str] = set()
    companies: set[str] = set()

    def harvest(node: dict) -> None:
        kind, label = node["kind"], node["label"]
        if kind == "account" and label.startswith("github:"):
            login = label[7:]
            # orgs collected via has_repo edges are orgs; heuristics:
            # caller filters by trying collect_org (404s are cheap-ish)
            github_orgs.add(login)
        elif kind == "domain":
            domains.add(label)
        elif kind == "person":
            people.add(label)
        elif kind == "company":
            companies.add(label)

    for n in frontier:
        nd = graph.node(n)
        if nd:
            harvest(nd)

    for _level in range(max(0, depth)):
        nxt: list[int] = []
        for nid in frontier:
            for nb in graph.neighbors(nid, direction="both"):
                harvest(nb)
                if nb["id"] not in visited:
                    visited.add(nb["id"])
                    nxt.append(nb["id"])
                    if len(visited) >= cap:
                        break
            if len(visited) >= cap:
                break
        frontier = nxt
        if not frontier or len(visited) >= cap:
            break

    return {
        "visited": len(visited),
        "github_orgs": sorted(github_orgs),
        "domains": sorted(domains),
        "people": sorted(people),
        "companies": sorted(companies),
    }

# ======================================================================
# SECTION: engine/engine.py
# ======================================================================

import heapq
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse


log = logging.getLogger(__name__)


@dataclass
class DomainSummary:
    domain: str
    pages: int = 0
    emails: dict = field(default_factory=dict)   # email -> kind (best classification seen)
    blocked_robots: int = 0
    browser_queued: int = 0
    intel_errors: int = 0
    error: str = ""
    skipped_done: bool = False

    def to_dict(self) -> dict:
        return {"domain": self.domain, "pages": self.pages, "emails": self.emails,
                "blocked_robots": self.blocked_robots, "browser_queued": self.browser_queued,
                "error": self.error, "skipped_done": self.skipped_done}


class Crawler:
    def __init__(self, cfg: CrawlConfig, stop_event: threading.Event | None = None,
                 cc_seed_urls: dict[str, list[str]] | None = None):
        self.cfg = cfg
        self.cfg.ensure_dirs()
        self.stop_event = stop_event or threading.Event()
        self.fetcher = Fetcher(cfg)
        self.frontier = Frontier(cfg.out_path(cfg.db_name))
        self.robots = RobotsCache(cfg.user_agent)
        self.cc_seed_urls = cc_seed_urls or {}
        self.graph = GraphDB(cfg.out_path(cfg.graph_name)) if cfg.use_graph else None
        self._priority_re = re.compile(cfg.follow_priority_re, re.I)
        self._results_fh = open(cfg.out_path(cfg.results_name), "a", encoding="utf-8")
        self._browser_path = cfg.out_path("browser_queue.jsonl")
        self._write_lock = threading.Lock()
        self._seq = 0
        self._seq_lock = threading.Lock()

    # -- lifecycle --------------------------------------------------------
    def close(self) -> None:
        try:
            self._results_fh.flush()
            self._results_fh.close()
        except Exception:
            pass
        self.frontier.close()
        if self.graph is not None:
            try:
                self.graph.close()
            except Exception:
                pass

    def _checkpoint_locked(self) -> None:
        """Crash-safe state: WAL checkpoint + state sidecar. Caller holds _write_lock."""
        try:
            self.frontier._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
        try:
            state = {"updated_at": time.time(), "stats": self.frontier.stats()}
            if self.graph is not None:
                state["graph"] = self.graph.stats()
            path = self.cfg.out_path("state.json")
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(state), encoding="utf-8")
            tmp.replace(path)
        except Exception:
            pass

    def _stopped(self) -> bool:
        return self.stop_event.is_set() or self.cfg.out_path(self.cfg.stop_name).exists()

    def _next_seq(self) -> int:
        with self._seq_lock:
            self._seq += 1
            return self._seq

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _base_candidates(domain: str) -> list[str]:
        d = domain.strip().rstrip("/")
        if "://" in d:
            return [d]
        if ":" in d or d.startswith(("127.", "localhost::", "[::1]")) or d.split(":")[0] in {"localhost"}:
            return [f"http://{d}"]
        return [f"https://{d}", f"http://{d}"]

    @staticmethod
    def _host_key(url: str) -> str:
        p = urlparse(url)
        return (p.hostname or "").lower()

    def _seed_urls(self, domain: str, origin: str) -> list[tuple[int, str, int]]:
        """(priority, url, depth) seeds: homepage, sitemap, commoncrawl."""
        seeds: list[tuple[int, str, int]] = [(100, origin + "/", 0)]
        if self.cfg.respect_robots:
            pass  # robots enforced at fetch time below
        try:
            for u in discover_sitemap_urls(origin, self.fetcher.fetch_text):
                pri = 80 if self._priority_re.search(u) else 40
                seeds.append((pri, u, 1))
        except Exception as e:  # noqa: BLE001
            log.debug("sitemap discovery failed for %s: %s", domain, e)
        for u in self.cc_seed_urls.get(domain, []):
            seeds.append((60 if self._priority_re.search(u) else 30, u, 1))
        return seeds

    # -- one domain -------------------------------------------------------
    def crawl_domain(self, domain: str) -> DomainSummary:
        summary = DomainSummary(domain=domain)
        self.frontier.register_domains([domain])  # idempotent; makes finish_domain stick even for direct calls
        if self.frontier.is_done(domain):
            summary.skipped_done = True
            return summary
        started = time.time()
        bases = self._base_candidates(domain)
        origin = bases[0]
        host = self._host_key(origin + "/") or domain.split(":")[0]

        robots_origin = origin
        def robots_fetch(u):
            return self.fetcher.fetch_text(u)

        def robots_allowed(url: str) -> bool:
            if not self.cfg.respect_robots:
                return True
            return self.robots.can_fetch(robots_origin, url, robots_fetch)

        heap: list[tuple[int, int, str, int]] = []  # (-priority, seq, url, depth)
        queued: set[str] = set()

        def push(priority: int, url: str, depth: int) -> None:
            key = url
            if key in queued:
                return
            queued.add(key)
            heapq.heappush(heap, (-priority, self._next_seq(), url, depth))

        for pri, url, depth in self._seed_urls(domain, origin):
            push(pri, url, depth)

        pages_done = 0
        gh_orgs: set[str] = set()
        while heap and not self._stopped():
            if pages_done >= self.cfg.max_pages_per_domain:
                break
            if (time.time() - started) > self.cfg.domain_time_budget:
                break
            negpri, _, url, depth = heapq.heappop(heap)
            if self.frontier.seen(url):
                continue
            path = urlparse(url).path or "/"
            if any(path.startswith(p) for p in self.cfg.skip_path_prefixes):
                continue
            if not robots_allowed(url):
                summary.blocked_robots += 1
                continue

            # polite pacing
            delay = self.cfg.delay_seconds
            if self.cfg.respect_robots:
                rd = self.robots.crawl_delay(robots_origin, url, robots_fetch)
                if rd:
                    delay = max(delay, min(float(rd), 30.0))
            if pages_done:
                time.sleep(delay)

            res = self.fetcher.fetch(url)
            final_url = res.final_url or url
            self.frontier.record_page(final_url, domain, res.status)
            pages_done += 1

            extraction = None
            rec = {
                "ts": time.time(), "domain": domain, "url": url, "final_url": final_url,
                "status": res.status, "depth": depth, "truncated": res.truncated,
                "attempts": res.attempts, "error": res.error or None,
                "title": "", "emails": [], "links_enqueued": 0,
            }
            if res.ok and res.text:
                extraction = extract_from_html(res.text, host, base_url=final_url)
                rec["title"] = extraction.title
                rec["emails"] = [e.to_dict() for e in extraction.emails]
                for e in extraction.emails:
                    prev = summary.emails.get(e.email)
                    # keep the most specific classification seen
                    rank = {"personal": 0, "personal_freemail": 1, "generic": 2, "third_party": 3, "placeholder": 4}
                    if prev is None or rank[e.kind] < rank.get(prev, 9):
                        summary.emails[e.email] = e.kind
                # graph deposit: page -> email edges + GitHub orgs seen in links
                if self.graph is not None:
                    for e in extraction.emails:
                        try:
                            self.graph.add_edge("page", final_url, "found_on", "email", e.email, final_url)
                        except Exception as exc:  # noqa: BLE001 - graph must never break crawling
                            log.debug("graph deposit failed %s: %s", final_url, exc)
                    try:
                        gh_orgs.update(github_intel.orgs_from_links(extraction.links))
                    except Exception:
                        pass
                # JS-empty heuristic: fetched fine but almost no text/links and no emails -> browser queue
                if len(extraction.text.strip()) < 300 and len(extraction.links) < 3 and not extraction.emails:
                    self._queue_browser(domain, final_url, "js_empty_or_thin")
                    summary.browser_queued += 1
                # enqueue same-site links
                if depth < self.cfg.max_depth:
                    added = 0
                    for href in extraction.links:
                        h = self._host_key(href)
                        if not (h == host or h.endswith("." + host)):
                            continue
                        hp = urlparse(href).path or "/"
                        if any(hp.startswith(p) for p in self.cfg.skip_path_prefixes):
                            continue
                        if self.frontier.seen(href) or href in queued:
                            continue
                        pri = 70 if self._priority_re.search(hp) else 20
                        push(pri, href, depth + 1)
                        added += 1
                    rec["links_enqueued"] = added
            elif not res.ok:
                self._queue_browser(domain, url, f"fetch_failed:{res.error or res.status}")
                summary.browser_queued += 1

            with self._write_lock:
                self._results_fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self._results_fh.flush()
                try:
                    import os as _os
                    _os.fsync(self._results_fh.fileno())
                except Exception:
                    pass
                self._checkpoint_locked()

        summary.pages = pages_done
        ok = pages_done > 0
        if not ok:
            summary.error = "no pages fetched"
        # intel phase: every collector isolated — failures logged, never raised
        self._run_intel(domain, gh_orgs, summary)
        self.frontier.finish_domain(domain, pages_done, len(summary.emails), ok)
        log.info("domain done %s pages=%d emails=%d intel_errors=%d browser_queued=%d blocked_robots=%d",
                 domain, pages_done, len(summary.emails), summary.intel_errors,
                 summary.browser_queued, summary.blocked_robots)
        return summary

    def _run_intel(self, domain: str, gh_orgs: set[str], summary: DomainSummary) -> None:
        """Post-domain intel collectors. Each wrapped: error -> next collector."""
        host = domain.split(":")[0]
        def guarded(name, fn):
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - keep going to the next collector/domain
                summary.intel_errors += 1
                log.warning("intel %s failed for %s: %s", name, domain, e)

        if self.graph is None:
            return
        g = self.graph
        if self.cfg.intel_dns:
            guarded("dns", lambda: dns_intel.collect_domain(g, host))
        if self.cfg.intel_registries:
            guarded("registries", lambda: registry_intel.collect_for_domain(g, host))
        if self.cfg.intel_hn:
            guarded("hn", lambda: hn_intel.search_by_domain(g, host))
        if self.cfg.intel_archive:
            guarded("archive", lambda: archive_intel.collect(g, host))
        if self.cfg.intel_github:
            seen_orgs: set[str] = set()
            for org in sorted(gh_orgs)[:3]:
                seen_orgs.add(org.lower())
                # only true orgs: collecting a personal account pulls their whole fork-world (noise)
                guarded(f"github:{org}", lambda o=org: github_intel.collect_org_mode(g, o, mode=self.cfg.github_mode)
                        if github_intel.is_org(o) else {"skipped": "not_an_org"})
            if self.cfg.graph_expand_depth > 0:
                def _expand():
                    hints = graphwalk.expand(
                        g, [("domain", host), ("company", host)],
                        depth=self.cfg.graph_expand_depth, cap=self.cfg.graph_expand_cap)
                    for org in hints["github_orgs"][:5]:
                        if org.lower() not in seen_orgs and github_intel.is_org(org):
                            github_intel.collect_org_mode(g, org, mode=self.cfg.github_mode)
                guarded("graphwalk", _expand)

    def _queue_browser(self, domain: str, url: str, reason: str) -> None:
        with self._write_lock:
            with open(self._browser_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"domain": domain, "url": url, "reason": reason, "ts": time.time()}) + "\n")

    # -- run --------------------------------------------------------------
    def crawl_domains(self, domains: list[str], show_progress: bool = True) -> list[DomainSummary]:
        self.frontier.register_domains(domains)
        todo = [d for d in domains if not self.frontier.is_done(d)]
        log.info("crawling %d/%d domains (%d already done)", len(todo), len(domains), len(domains) - len(todo))
        summaries: list[DomainSummary] = []
        progress = None
        if show_progress:
            try:
                from tqdm import tqdm
                progress = tqdm(total=len(todo), desc="domains", unit="domain")
            except Exception:
                progress = None
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.workers)) as pool:
            futs = {pool.submit(self.crawl_domain, d): d for d in todo}
            for fut in as_completed(futs):
                d = futs[fut]
                try:
                    s = fut.result()
                except Exception as e:  # noqa: BLE001 - one bad domain must not kill the run
                    s = DomainSummary(domain=d, error=str(e)[:300])
                    log.warning("FALLBACK domain crashed %s: %s", d, e)
                summaries.append(s)
                if progress:
                    progress.update(1)
                    progress.set_postfix(domain=d, pages=s.pages, emails=len(s.emails), refresh=False)
            # supervisor retry: any domain that produced nothing gets ONE fresh walker attempt
            failed = [s.domain for s in summaries if s.pages == 0 and not s.skipped_done and not self._stopped()]
            for d in failed:
                log.info("FALLBACK retry with fresh walker: %s", d)
                try:
                    # allow retry by clearing the failed mark (frontier keeps 'failed' status, not 'done')
                    s = pool.submit(self.crawl_domain, d).result()
                    if s.pages > 0:
                        summaries = [x if x.domain != d else s for x in summaries]
                except Exception as e:  # noqa: BLE001
                    log.warning("FALLBACK retry also failed %s: %s", d, e)
        if progress:
            progress.close()
        log.info("crawl_domains complete: %d summaries, %d with emails",
                 len(summaries), sum(1 for s in summaries if s.emails))
        return summaries

# ======================================================================
# SECTION: cli/cli.py
# ======================================================================

import argparse
import logging
import signal
import sys
import threading
import time
from pathlib import Path



def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="crawler", description="Exhaustive email-yielding site crawler for internship leads.")
    p.add_argument("--from-project", action="store_true", help="seed domains from leads/enriched/*.md + HN files")
    p.add_argument("--seed-hn", action="store_true", help="include HN email-file domains (default with --from-project)")
    p.add_argument("--domains-file", type=Path, help="file with one domain per line (# comments allowed)")
    p.add_argument("--domain", action="append", default=[], help="single domain (repeatable)")
    p.add_argument("--with-crtsh", action="store_true", help="expand seeds via crt.sh subdomains")
    p.add_argument("--with-commoncrawl", action="store_true", help="also seed priority URLs from Common Crawl index")
    p.add_argument("--intel-github", action="store_true", help="GitHub org/repo/contributor/commit intel into graph")
    p.add_argument("--github-mode", choices=["api", "clone", "both"], default="api", dest="github_mode",
                   help="api=REST calls, clone=blobless clones + local git log (no API hammering), both=both")
    p.add_argument("--intel-registries", action="store_true", help="npm/PyPI maintainer intel into graph")
    p.add_argument("--intel-dns", action="store_true", help="DNS DMARC/MX intel into graph")
    p.add_argument("--intel-hn", action="store_true", help="HN comments-by-domain intel into graph")
    p.add_argument("--intel-archive", action="store_true", help="Wayback/Common Crawl snapshot deposits into graph")
    p.add_argument("--graph-expand-depth", type=int, default=0, dest="graph_expand_depth", help="relationship-walk depth over graph (0=off)")
    p.add_argument("--no-graph", action="store_true", help="disable graph store")
    p.add_argument("--workers", type=int, default=None)
    p.add_argument("--max-pages", type=int, default=None, dest="max_pages")
    p.add_argument("--max-depth", type=int, default=None, dest="max_depth")
    p.add_argument("--delay", type=float, default=None)
    p.add_argument("--budget", type=int, default=None, help="per-domain time budget seconds")
    p.add_argument("--max-domains", type=int, default=None, dest="max_domains", help="cap domains this run/cycle")
    p.add_argument("--out-dir", type=Path, default=None, dest="out_dir")
    p.add_argument("--continuous", action="store_true", help="loop forever: re-seed, crawl pending, sleep, repeat")
    p.add_argument("--cycle-sleep", type=int, default=300, dest="cycle_sleep")
    p.add_argument("--no-robots", action="store_true", help="disable robots.txt respect (default: respect)")
    p.add_argument("--proxy", default=None, help="opt-in HTTP proxy URL (default: none/direct)")
    return p


def collect_domains(args, cfg: CrawlConfig) -> list[str]:
    domains: set[str] = set()
    if args.from_project:
        domains.update(seedlib.project_domains(PROJECT_ROOT, include_hn=not args.seed_hn))
    if args.domains_file:
        for line in args.domains_file.read_text(errors="ignore").splitlines():
            d = line.strip()
            if d and not d.startswith("#"):
                domains.add(d)
    domains.update(args.domain or [])
    if args.with_crtsh and domains:
        domains.update(seedlib.crtsh_expand(sorted(domains)))
    # NOTE: --max-domains is applied in run_cycle AFTER frontier filtering,
    # otherwise continuous mode would re-collect the same first-N done seeds.
    return sorted(domains)


def apply_args(cfg: CrawlConfig, args) -> None:
    if args.workers:
        cfg.workers = args.workers
    if args.max_pages:
        cfg.max_pages_per_domain = args.max_pages
    if args.max_depth is not None:
        cfg.max_depth = args.max_depth
    if args.delay is not None:
        cfg.delay_seconds = args.delay
    if args.budget:
        cfg.domain_time_budget = args.budget
    if args.out_dir:
        cfg.out_dir = args.out_dir
    if args.no_robots:
        cfg.respect_robots = False
    if args.proxy:
        cfg.proxy_url = args.proxy
    cfg.intel_github = bool(args.intel_github)
    cfg.github_mode = args.github_mode or "api"
    cfg.intel_registries = bool(args.intel_registries)
    cfg.intel_dns = bool(args.intel_dns)
    cfg.intel_hn = bool(args.intel_hn)
    cfg.intel_archive = bool(args.intel_archive)
    cfg.graph_expand_depth = args.graph_expand_depth or 0
    if args.no_graph:
        cfg.use_graph = False


def run_cycle(cfg: CrawlConfig, args, stop_event: threading.Event) -> list:
    domains = collect_domains(args, cfg)
    cc_seeds: dict[str, list[str]] = {}
    if args.with_commoncrawl and domains:
        index = seedlib.commoncrawl_latest_index()
        for d in domains:
            urls = seedlib.commoncrawl_seed_urls(d, index=index, limit=20)
            if urls:
                cc_seeds[d] = urls
    crawler = Crawler(cfg, stop_event=stop_event, cc_seed_urls=cc_seeds)
    try:
        crawler.frontier.register_domains(domains)
        pending = [d for d in domains if not crawler.frontier.is_done(d)]
        if args.max_domains:
            pending = pending[: args.max_domains]
        return crawler.crawl_domains(pending)
    finally:
        crawler.close()


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config_from_env()
    apply_args(cfg, args)
    cfg.ensure_dirs()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(sys.stderr),
            logging.FileHandler(cfg.out_path(cfg.log_name), encoding="utf-8"),
        ],
    )
    log = logging.getLogger("crawler.cli")

    pid_path = cfg.out_path("crawler.pid")
    pid_path.write_text(str(__import__("os").getpid()))
    stop_event = threading.Event()

    def _signal_handler(signum, frame):  # noqa: ANN001 - signal signature
        log.info("signal %s received, stopping after current page", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)

    try:
        cycle = 0
        while not stop_event.is_set() and not cfg.out_path(cfg.stop_name).exists():
            cycle += 1
            log.info("=== cycle %d ===", cycle)
            try:
                summaries = run_cycle(cfg, args, stop_event)
            except Exception:  # noqa: BLE001 - a dead cycle must never kill continuous mode
                log.exception("cycle %d crashed; continuing to next cycle", cycle)
                summaries = []
            total_emails = sum(len(s.emails) for s in summaries)
            log.info("cycle %d done: domains=%d pages=%d emails=%d",
                     cycle, len(summaries), sum(s.pages for s in summaries), total_emails)
            if not args.continuous:
                break
            # interruptible sleep between cycles
            waited = 0
            while waited < args.cycle_sleep and not stop_event.is_set():
                if cfg.out_path(cfg.stop_name).exists():
                    break
                time.sleep(min(5, args.cycle_sleep - waited))
                waited += 5
    finally:
        try:
            pid_path.unlink(missing_ok=True)
        except Exception:
            pass
    return 0




if __name__ == "__main__":
    raise SystemExit(main())
