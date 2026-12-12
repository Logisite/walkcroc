#!/usr/bin/env python3
"""leadcrawler — single-file module (generated from src/leadcrawler by build_singlefile.py; package is source of truth)."""
from __future__ import annotations
import types as _types

# ======================================================================
# SECTION: core/config.py
# ======================================================================

"""Configuration for the internship lead crawler.

All tunables live here so worker behaviour can be changed in one place:
concurrency, per-domain pacing, page/depth caps, retry policy, output
locations, and the polite-crawl defaults (robots respect, no proxy).

The crawler deliberately has **no proxy support enabled by default**: the
fleet runs with direct egress. A proxy URL may be supplied explicitly,
but nothing in this codebase routes through the local proxy from
Movement 16 unless the operator asks for it.
"""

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
    scope_intel_to_seeds: bool = True    # drop intel deposits whose email domain is off-seed (noise guard)
    reorganise_each_cycle: bool = True   # junk-sweep + reclassify + prune after every cycle
    graph_name: str = "graph.db"
    intel_github: bool = False
    clone_lane: bool = False             # full-clone mining lane (inside mega, not a separate script)
    deep_lane: bool = True               # Camoufox deep walks inside mega (former deep_crawler)
    deep_max_pages: int = 15             # per-domain page cap for the deep lane
    browser_workers: int = 3             # parallel Camoufox processes for browser/deep lanes (own device each)
    deepen_pass: bool = True             # second, deeper HTTP pass over domains that yielded emails
    deepen_max_pages: int = 80           # page cap for the deepen pass
    deepen_max_depth: int = 25           # link depth for the deepen pass (pass 1 uses max_depth=3)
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
# Canonical list lives in generic_localparts.txt beside this file (single-file
# builds copy it next to leadcrawler.py); the embedded core set below is the
# fallback so classification never silently degrades to "everything personal".
_GENERIC_CORE = frozenset({
    "info", "contact", "hello", "hi", "hey", "team", "office", "support",
    "help", "sales", "marketing", "careers", "jobs", "job", "hiring",
    "recruiting", "talent", "hr", "admin", "noreply", "no-reply",
    "webmaster", "postmaster", "abuse", "security", "privacy", "legal",
    "press", "media", "pr", "inquiries", "enquiries", "general",
    "founders", "apply", "applications", "work", "join", "inbox",
})


def _load_generic_localparts() -> frozenset[str]:
    entries = set(_GENERIC_CORE)
    here = Path(__file__).resolve().parent
    for cand in (here / "generic_localparts.txt",
                 here.parent / "generic_localparts.txt",
                 here.parent.parent / "generic_localparts.txt"):
        if cand.exists():
            for line in cand.read_text(encoding="utf-8").splitlines():
                w = line.strip().lower()
                if w and not w.startswith("#"):
                    entries.add(w)
            break
    return frozenset(entries)


GENERIC_LOCALPARTS = _load_generic_localparts()

# Domains that appear in demo/placeholder content. Addresses at these are
# never filed as real leads.
PLACEHOLDER_DOMAINS = frozenset({
    "example.com", "example.org", "example.net", "example.edu",
    "acme.com", "acme.org", "acme.inc", "domain.com", "yourdomain.com",
    "company.com", "test.com", "localhost", "email.com",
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

"""Pydantic boundary models for the crawler.

Config, fetch results, extraction output, and JSONL page records are
validated/serialised through these models so bad values fail loudly at
the edge instead of corrupting the graph or the append-only logs.
Engine internals keep using plain dataclasses/dicts for speed; these
models are the contracts at I/O boundaries (CLI -> config, fetcher ->
engine, engine -> results.jsonl).
"""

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

"""robots.txt handling via protego (with a tiny pure-python fallback).

We respect robots.txt by default: `CrawlConfig.respect_robots` gates every
fetch in the engine. Parse failures never crash a crawl — an unreadable
robots.txt is treated as "allow all" but recorded in the page results so
the operator can see it happened.
"""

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

"""Email extraction and classification from fetched pages.

Pipeline per page:
  1. BeautifulSoup parse (lxml if available, else html.parser)
  2. visible text + mailto: hrefs + Cloudflare data-cfemail attributes
  3. de-obfuscation pass ([at]/[dot]/spaced forms) on the text
  4. regex harvest, lower-cased dedupe
  5. classification per address: personal / generic / personal_freemail /
     third_party / placeholder, with a context snippet for audit

Classification rules encode the project policy: named-person mailboxes at
the crawled domain (or a known freemail) are leads; functional boxes are
generic; addresses belonging to other organisations (testimonials, demo
content, customer logos) are third-party and never filed against the
crawled company.
"""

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

"""HTTP fetching with httpx: per-thread clients, size caps, polite retries.

Design notes:
- One httpx.Client per worker thread (thread-local), connection limits set
  to 1 per origin so a thread never hammers a single site.
- Responses are stream-read with a hard byte cap; oversized bodies are
  truncated and flagged instead of being buffered whole.
- 429/502/503/504 and transport errors retry with exponential backoff,
  honouring Retry-After (capped). Other 4xx fail fast.
- No proxy by default (direct egress). `proxy_url` config is plumbed
  through httpx's proxy= so an operator *can* opt in explicitly.
"""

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
            # 8 connections: per-domain fetching stays sequential+polite
            # (delay + robots), the pool just stops serialising 10 workers
            limits = httpx.Limits(max_connections=8, max_keepalive_connections=4)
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

"""SQLite frontier: resume state, URL dedupe, domain bookkeeping.

The append-only JSONL results file is the source of truth for *emails*;
this DB is the source of truth for *what has already been crawled* so a
restarted or continuous run never redoes finished domains. WAL mode +
one connection guarded by a lock (worker threads share it safely).
"""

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
            CREATE TABLE IF NOT EXISTS queued_urls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                domain TEXT NOT NULL,
                url_hash TEXT NOT NULL,
                url TEXT NOT NULL,
                priority INTEGER NOT NULL DEFAULT 0,
                depth INTEGER NOT NULL DEFAULT 0,
                UNIQUE(domain, url_hash)
            );
            CREATE INDEX IF NOT EXISTS idx_queue_domain_pri ON queued_urls(domain, priority DESC, id);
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

    # durable per-domain URL queue, priority DESC then FIFO
    def enqueue_url(self, domain: str, url: str, priority: int, depth: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO queued_urls(domain, url_hash, url, priority, depth) "
                "VALUES (?,?,?,?,?)", (domain, url_hash(url), url, priority, depth))
            self._conn.commit()
            return cur.rowcount > 0

    def dequeue_url(self, domain: str, url: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM queued_urls WHERE domain=? AND url_hash=?",
                (domain, url_hash(url)))
            self._conn.commit()

    def queued_urls(self, domain: str) -> list[tuple[int, str, int]]:
        """All queued (priority, url, depth) rows for a domain, pop order."""
        with self._lock:
            return [(p, u, d) for u, p, d in self._conn.execute(
                "SELECT url, priority, depth FROM queued_urls WHERE domain=? "
                "ORDER BY priority DESC, id ASC", (domain,)).fetchall()]

    def queue_len(self, domain: str) -> int:
        with self._lock:
            return self._conn.execute(
                "SELECT COUNT(*) FROM queued_urls WHERE domain=?", (domain,)).fetchone()[0]

    def finish_domain_status(self, domain: str, pages: int, emails_found: int, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE domains SET status=?, pages=?, emails_found=?, updated_at=? WHERE domain=?",
                (status, pages, emails_found, time.time(), domain))
            self._conn.commit()

    def reopen_domain(self, domain: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM visited WHERE domain=?", (domain,))
            self._conn.execute(
                "UPDATE domains SET status='pending', updated_at=? WHERE domain=?",
                (time.time(), domain))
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

"""Graph store: people / companies / domains / repos / accounts / emails.

SQLite-backed node+edge graph (WAL, thread-safe via a lock). Nodes are
keyed by (type, normalised label) so the same person discovered via
GitHub, npm, and a homepage collapses into one node; edges carry the
provenance (source URL/API, timestamp) of every relationship claim.

Node types:  person | company | domain | repo | account | email | page
Edge types:  authored_commit | contributor_to | maintainer_of |
             member_of | works_at | owns_domain | publishes_package |
             found_on | reports_to | same_as_candidate | mentions

The graph is the integration point for every intel module: HTTP crawl,
GitHub, registries, DNS, HN, and archives all deposit here, and
relationship walking (graphwalk) traverses edges to discover new
people/companies/repos that no single source listed directly.
"""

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

"""Sitemap discovery: /sitemap.xml + sitemapindex recursion.

Sitemaps are the single highest-density page list a site publishes.
The engine seeds its BFS queue from sitemap URLs (priority-filtered)
before following homepage links, so about/team/contact pages buried
three clicks deep still get crawled within the page budget.
"""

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

"""Seed discovery: where crawl targets come from (never hardcoded lists).

Sources, in order of trust:
  1. Project lead files (`leads/enriched/*.md` website column + HN emails file)
  2. crt.sh certificate-transparency subdomains (registrable mapping)
  3. Common Crawl index (already-crawled URLs per domain as page seeds)

Everything is parsed from files/APIs at runtime — add a lead to the
Markdown tables and the next cycle picks it up automatically. That is
what makes continuous mode useful: the seed set grows as research does.
"""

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

seedlib = _types.SimpleNamespace(_registrable=_registrable, domains_from_markdown_tables=domains_from_markdown_tables, domains_from_hn_emails=domains_from_hn_emails, discovered_domains=discovered_domains, _western=_western, project_domains=project_domains, _get_json=_get_json, crtsh_expand=crtsh_expand, commoncrawl_latest_index=commoncrawl_latest_index, commoncrawl_seed_urls=commoncrawl_seed_urls)  # single-file shim for intel/seeds.py

# ======================================================================
# SECTION: intel/github.py
# ======================================================================

"""GitHub intelligence: orgs → repos → contributors → commit-author emails.

This is the codified version of the manual GitHub passes (API queries +
full-history clone mining). Unauthenticated GitHub API allows ~60 req/hr
per IP, so calls are bounded and every failure is recorded, not fatal:

- org members endpoint is often empty for public orgs → contributors and
  commit authors are the reliable people source.
- Commit author emails: recent commits on active repos are heavily
  noreply-masked; older commits frequently carry real addresses. We scan
  the first pages of recent history (configurable) and keep every
  non-noreply author email found, with the commit count as evidence.

Graph deposits: account(github:org) -has_repo-> repo node;
person -contributor_to/authored_commit-> repo; person -has_account->
account(github:login); person -has_email-> email; person -works_at->
company (from profile company field); account -blog-> domain.
"""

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
                 delay: float = 0.4, seed_domains: set[str] | None = None) -> dict:
    """Deposit contributors/commit emails. If seed_domains given, emails
    off-seed are counted as noise_skipped and NOT deposited (the noise
    guard lives here, not just in the engine's page deposits)."""
    """Deposit repo, contributors, and commit-author emails. Returns stats."""
    stats = {"repo": f"{owner}/{repo}", "contributors": 0, "commit_emails": 0, "noise_skipped": 0, "errors": []}
    def _on_seed(email: str) -> bool:
        if not seed_domains:
            return True
        dom = email.partition("@")[2].lower()
        return any(dom == s or dom.endswith("." + s) for s in seed_domains)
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
            if not _on_seed(email):
                stats["noise_skipped"] += 1
                continue
            person_name = name or c.get("author", {}).get("login", email)
            graph.add_edge("person", person_name, "authored_commit", "repo", repo_label,
                           f"https://github.com/{owner}/{repo}/commit/{c.get('sha','')}")
            graph.add_edge("person", person_name, "has_email", "email", email,
                           f"https://github.com/{owner}/{repo}/commit/{c.get('sha','')}")
            stats["commit_emails"] += 1
    return stats


def collect_org(graph, org: str, source: str = "", max_repos: int = 10,
                commit_pages: int = 2, delay: float = 0.4, seed_domains=None) -> dict:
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
                          commit_pages=commit_pages, delay=delay, seed_domains=seed_domains)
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


def collect_local_repo(graph, path, label: str, source: str = "", header_sweep: bool = False, seed_domains=None) -> dict:
    """Mine a LOCAL git checkout: commit authors + optional header sweep.

    No GitHub API calls at all — this is the clone-first route that
    avoids hammering the unauthenticated API quota. Full history is
    scanned, so older personal addresses buried under name variants
    (the suchintansingh@ / sammy.sidhu@ pattern) are found too.
    """
    stats = {"repo": label, "commit_emails": 0, "header_emails": 0, "noise_skipped": 0, "errors": []}
    def _on_seed(email: str) -> bool:
        if not seed_domains:
            return True
        dom = email.partition("@")[2].lower()
        return any(dom == s or dom.endswith("." + s) for s in seed_domains)
    graph.upsert_node("repo", label, {})
    try:
        authors = _git_log_authors(path)
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"git log: {type(e).__name__}")
        return stats
    for (name, email), n in authors.items():
        if not email or "noreply.github.com" in email:
            continue
        if not _on_seed(email):
            stats["noise_skipped"] += 1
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
                # same noise guard as commit mining: header sweeps harvest
                # demo fixtures (example.com/test/org addresses in test data)
                dom = email.partition("@")[2].lower()
                if dom in {"example.com", "example.test", "example.org", "example.net", "acme.com"} \
                        or dom.rsplit(".", 1)[-1] in {"example", "test", "invalid", "localhost"}:
                    stats["noise_skipped"] += 1
                    continue
                if not _on_seed(email):
                    stats["noise_skipped"] += 1
                    continue
                graph.add_edge("repo", label, "contains_email", "email", email, f"{label}:{fpath}")
                stats["header_emails"] += 1
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"header grep: {type(e).__name__}")
    return stats


def collect_repo_clone(graph, owner: str, repo: str, cleanup: bool = True,
                       header_sweep: bool = False, seed_domains=None) -> dict:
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
                                  header_sweep=header_sweep, seed_domains=seed_domains)
    finally:
        if cleanup:
            shutil.rmtree(base, ignore_errors=True)


def collect_org_clone(graph, org: str, max_repos: int = 5, cleanup: bool = True,
                      header_sweep: bool = False, seed_domains=None) -> dict:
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
                                                      header_sweep=header_sweep, seed_domains=seed_domains))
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
        out["api"] = collect_org(graph, org, seed_domains=kwargs.get("seed_domains"),
                                 **{k: v for k, v in kwargs.items()
                                    if k in ("max_repos", "commit_pages", "delay")})
    if mode in ("clone", "both"):
        sd = kwargs.get("seed_domains")
        out["clone"] = collect_org_clone(graph, org, seed_domains=sd,
                                         **{k: v for k, v in kwargs.items()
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

github_intel = _types.SimpleNamespace(_api=_api, _person_from_user=_person_from_user, collect_repo=collect_repo, collect_org=collect_org, collect_user=collect_user, _git_log_authors=_git_log_authors, _git_header_grep=_git_header_grep, collect_local_repo=collect_local_repo, collect_repo_clone=collect_repo_clone, collect_org_clone=collect_org_clone, account_type=account_type, is_org=is_org, collect_org_mode=collect_org_mode, orgs_from_links=orgs_from_links)  # single-file shim for intel/github.py

# ======================================================================
# SECTION: intel/registries.py
# ======================================================================

"""Package-registry intelligence: npm + PyPI maintainer emails.

Maintainer identities are public registry metadata by design, and they
leak exactly the addresses lead-gen needs (found in practice:
Skyvern's npm maintainers, Spur's Brindha via @spurtest/cli, Jay's
company address via PyPI daft). Both registries are queried over their
public JSON APIs; results deposit into the graph as
person -maintainer_of-> package(npm:/pypi:) and person -has_email-> email.
"""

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


def npm_search(graph, query: str, size: int = 10, seed_domains=None) -> dict:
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
                if seed_domains:
                    dom = email.partition("@")[2].lower()
                    if not any(dom == s or dom.endswith("." + s) for s in seed_domains):
                        stats["noise_skipped"] = stats.get("noise_skipped", 0) + 1
                        continue
                _deposit_maintainer(graph, m.get("name") or "", email, label,
                                    f"https://www.npmjs.com/package/{name}")
                stats["maintainers"] += 1
    return stats


def pypi_project(graph, project: str, seed_domains=None) -> dict:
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
                if seed_domains:
                    dom = e.partition("@")[2].lower()
                    if not any(dom == s or dom.endswith("." + s) for s in seed_domains):
                        stats["noise_skipped"] = stats.get("noise_skipped", 0) + 1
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
    stats["npm"].append(npm_search(graph, token, seed_domains={domain} if domain else None))
    for proj in (package_hints or []):
        # hint may be "npm:<name>" or "pypi:<name>" or a bare project name
        if proj.startswith("pypi:"):
            stats["pypi"].append(pypi_project(graph, proj[5:]))
        elif proj.startswith("npm:"):
            stats["npm"].append(npm_search(graph, proj[4:]))
        else:
            stats["pypi"].append(pypi_project(graph, proj))
    return stats

registry_intel = _types.SimpleNamespace(_get=_get, _deposit_maintainer=_deposit_maintainer, npm_search=npm_search, pypi_project=pypi_project, collect_for_domain=collect_for_domain)  # single-file shim for intel/registries.py

# ======================================================================
# SECTION: intel/dns.py
# ======================================================================

"""DNS intelligence via Google DNS-over-HTTPS JSON API.

The gold here is the DMARC record: `rua=mailto:<mailbox>` is a public,
machine-readable pointer to a real mailbox — at Kastle it names the CTO
(nitish@kastle.ai). MX/SPF reveal mail infrastructure (provider intel
that corroborates company identity); verification TXT strings are
recorded as props, never treated as contact addresses.
"""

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

dns_intel = _types.SimpleNamespace(_resolve=_resolve, collect_domain=collect_domain)  # single-file shim for intel/dns.py

# ======================================================================
# SECTION: intel/hn.py
# ======================================================================

"""Hacker News intelligence via the Algolia HN API.

Three entry points, all depositing account(person) -has_email-> email
edges with the comment URL as provenance:

- by_name:      comments mentioning a person/company name
- by_domain:    comments containing @<domain> (finds colleagues' posts
                that name-search misses)
- by_username:  a HN user's own comments (author filter via query)

Algolia indexes full comment text, so an email printed in a 2019
comment is still here — HN is an inadvertent permanent email archive
for its power users, which is exactly how Suchintan's company address
was corroborated.
"""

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

hn_intel = _types.SimpleNamespace(_search=_search, _deposit_hits=_deposit_hits, search_by_name=search_by_name, search_by_domain=search_by_domain, search_by_username=search_by_username)  # single-file shim for intel/hn.py

# ======================================================================
# SECTION: intel/archive.py
# ======================================================================

"""Archive intelligence: Wayback CDX + Common Crawl index deposits.

Both archives preserve pages (and emails) that live sites have deleted.
Recorded reality from this project: archive.org rate-limits hard from
cloud IPs (CDX 503s, snapshot 429s, browser goto timeouts even through
a rotated egress). This module therefore:

- treats every archive error as data (recorded in stats, never fatal),
- deposits page nodes + archived_at edges for whatever it can list,
- leaves content extraction to the fetcher/browser layer (snapshot
  bodies are fetched by the engine when a URL is actually crawled).

Common Crawl side reuses seeds.commoncrawl_seed_urls (index query only;
WARC payload fetching stays in the CC hunt scripts, not the hot path).
"""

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

archive_intel = _types.SimpleNamespace(wayback_snapshots=wayback_snapshots, collect=collect)  # single-file shim for intel/archive.py

# ======================================================================
# SECTION: intel/graphwalk.py
# ======================================================================

"""Relationship walking over the graph: the "walk every relationship" layer.

expand() does a bounded BFS from seed nodes (domains/companies) over
graph edges in both directions and returns *hints* for the next intel
round: GitHub orgs to collect, person names to HN-search, domains to
crawl. This is how one homepage email turns into a whole org chart:

    domain -> repo (has_repo) -> contributor persons -> their other
    repos -> other orgs -> more persons -> their emails...

Caps are enforced by the caller (config.graph_expand_cap counts new
nodes visited); depth defaults to 2 (seed -> neighbours -> neighbours'
neighbours) so a single seed cannot explode into the whole graph.
"""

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

graphwalk = _types.SimpleNamespace(expand=expand)  # single-file shim for intel/graphwalk.py

# ======================================================================
# SECTION: engine/scheduler.py
# ======================================================================

"""Scoped intel deposits, prioritised pending domains, per-cycle graph reorganisation."""

import logging
import re
import time
from pathlib import Path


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

# ======================================================================
# SECTION: engine/engine.py
# ======================================================================

"""Crawl engine: domain-parallel BFS over HTTP (httpx), Camoufox queue for JS.

Shape of a run:
  seeds -> frontier.register -> ThreadPoolExecutor(workers)
    -> crawl_domain(domain) per worker thread:
         robots -> sitemap seeds -> BFS (priority queue)
         -> fetch -> extract -> append JSONL -> frontier.record_page
         -> JS-empty/failed pages appended to browser_queue.jsonl
       -> frontier.finish_domain (resume-safe)

Browser fallback is intentionally decoupled: pages that need JS are
queued to a JSONL file consumed by `browser_worker_vm.py` on the VM
(Camoufox). The local engine never imports camoufox.

Stop conditions: --max-domains cap, per-domain time budget, STOP file
in the output dir, or SIGINT/SIGTERM via cli's stop event.
"""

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

pass  # github_intel: global shim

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
                 cc_seed_urls: dict[str, list[str]] | None = None,
                 seed_domains: set[str] | None = None):
        self.cfg = cfg
        self.cfg.ensure_dirs()
        self.stop_event = stop_event or threading.Event()
        self.fetcher = Fetcher(cfg)
        self.frontier = Frontier(cfg.out_path(cfg.db_name))
        self.robots = RobotsCache(cfg.user_agent)
        self.cc_seed_urls = cc_seed_urls or {}
        # registrable seed set for noise scoping (populated by crawl_domains)
        self.seed_domains: set[str] = {d.lower().removeprefix("www.") for d in (seed_domains or set())}
        self._noise_skipped = 0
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
        """(priority, url, depth) seeds: homepage, sitemap (capped at 20), commoncrawl."""
        seeds: list[tuple[int, str, int]] = [(100, origin + "/", 0)]
        sm_urls: list[str] = []
        try:
            sm_urls = discover_sitemap_urls(origin, self.fetcher.fetch_text)
        except Exception as e:  # noqa: BLE001
            log.debug("sitemap discovery failed for %s: %s", domain, e)
        sm_urls.sort(key=lambda u: (0 if self._priority_re.search(u) else 1, u))
        for u in sm_urls[:20]:
            pri = 80 if self._priority_re.search(u) else 40
            seeds.append((pri, u, 1))
        if len(sm_urls) < 5 and domain not in self.cc_seed_urls:
            try:
                idx = seedlib.commoncrawl_latest_index()
                if idx:
                    self.cc_seed_urls[domain] = seedlib.commoncrawl_seed_urls(domain, index=idx, limit=20)
            except Exception as e:  # noqa: BLE001 - CC is a fallback, never fatal
                log.debug("commoncrawl seeds failed for %s: %s", domain, e)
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
            self.frontier.enqueue_url(domain, url, priority, depth)

        for pri, url, depth in self.frontier.queued_urls(domain):
            if url not in queued:
                queued.add(url)
                heapq.heappush(heap, (-pri, self._next_seq(), url, depth))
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
            self.frontier.dequeue_url(domain, url)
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
                # Page deposits are already scoped by the crawl target (a
                # freemail printed on the seed company's own site is a lead),
                # so only junk is dropped here. The noise guard for
                # third-party intel (GitHub/registries) lives in those
                # collectors via seed_domains, and reorganise() prunes any
                # github/npm-only residue each cycle.
                if self.graph is not None:
                    for e in extraction.emails:
                        if is_junk_email(e.email):
                            self._noise_skipped += 1
                            continue
                        if e.kind in ("generic", "placeholder"):
                            self._noise_skipped += 1
                            continue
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
        # intel phase: every collector isolated, failures logged, never raised
        self._run_intel(domain, gh_orgs, summary)
        remaining = self.frontier.queue_len(domain)
        if remaining > 0 and ok:
            self.frontier.finish_domain_status(domain, pages_done, len(summary.emails), "partial")
            log.info("domain partial %s pages=%d emails=%d queued_branches=%d",
                     domain, pages_done, len(summary.emails), remaining)
        else:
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
                guarded(f"github:{org}", lambda o=org: github_intel.collect_org_mode(
                            g, o, mode=self.cfg.github_mode, seed_domains=self.seed_domains)
                        if github_intel.is_org(o) else {"skipped": "not_an_org"})
            if self.cfg.graph_expand_depth > 0:
                def _expand():
                    hints = graphwalk.expand(
                        g, [("domain", host), ("company", host)],
                        depth=self.cfg.graph_expand_depth, cap=self.cfg.graph_expand_cap)
                    for org in hints["github_orgs"][:5]:
                        if org.lower() not in seen_orgs and github_intel.is_org(org):
                            github_intel.collect_org_mode(g, org, mode=self.cfg.github_mode,
                                                          seed_domains=self.seed_domains)
                guarded("graphwalk", _expand)

    def _queue_browser(self, domain: str, url: str, reason: str) -> None:
        if is_asset_url(url):
            return
        with self._write_lock:
            with open(self._browser_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"domain": domain, "url": url, "reason": reason, "ts": time.time()}) + "\n")

    # -- run --------------------------------------------------------------
    def crawl_domains(self, domains: list[str], show_progress: bool = True) -> list[DomainSummary]:
        self.frontier.register_domains(domains)
        if not self.seed_domains:
            self.seed_domains = {d.lower().split(":")[0].removeprefix("www.") for d in domains}
        todo = [d for d in domains if not self.frontier.is_done(d)]
        # forward-search priority: graph-connected/yielding domains first
        todo = prioritise(todo, self.graph, self.seed_domains)
        log.info("crawling %d/%d domains (%d already done, prioritised)", len(todo), len(domains), len(domains) - len(todo))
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
        log.info("crawl_domains complete: %d summaries, %d with emails (noise_skipped=%d)",
                 len(summaries), sum(1 for s in summaries if s.emails), self._noise_skipped)
        if self.graph is not None and self.cfg.reorganise_each_cycle and not self._stopped():
            try:
                report = reorganise(self.graph, self.seed_domains, self.cfg.out_dir)
                log.info("reorganise after cycle: removed_junk=%d reclassified=%d",
                         report.get("removed_junk_emails", 0), report.get("reclassified", 0))
            except Exception as e:  # noqa: BLE001 - reorganisation must never kill the run
                log.warning("reorganise failed (continuing): %s", e)
        return summaries

# ======================================================================
# SECTION: engine/mega.py
# ======================================================================

"""Mega-crawler orchestrator: ONE crawler, two lanes, one frontier+graph.

Architecture (single system, not separate crawlers):

    seeds (project files / discovered TSV / crt.sh / Common Crawl)
      -> frontier (SQLite, shared resume state)
      -> engine (httpx lane, N workers):
           fetch -> extract -> graph deposit -> results.jsonl
           JS-empty/failed pages -> browser lane queue
      -> browser lane (Camoufox, VM): renders queued pages (+ follow
         link), extracts, appends browser_results.jsonl
      -> intel collectors (GitHub clone/api, registries, DNS, HN,
         archives) deposit into the SAME graph
      -> graphwalk expansion surfaces new orgs/people/domains, which
         re-enter as seeds next cycle
      -> continuous cycles until STOP

Lane selection is automatic per page: httpx first; the browser lane
only takes pages httpx couldn't meaningfully read. State is saved
after every page in both lanes (fsync + checkpoint), so either lane
can be killed and resumed on the spot.
"""

import json
import logging
import threading
import time
from pathlib import Path


log = logging.getLogger(__name__)

import re as _re_mod

_EMAIL_RE = _re_mod.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_START_RE = _re_mod.compile(r"(about|team|contact|career|legal|privacy|terms|manifesto|blog|company|imprint|people|join|author)", _re_mod.I)
_SKIP_PREFIXES = ("/cdn-cgi/", "/wp-admin/", "/wp-login", "/cart", "/checkout", "/login", "/signup", "/register", "/account")
_BROWSER = None


def _cf_decode(hexstr):
    try:
        return "".join(chr(x ^ int(hexstr[i:i + 2], 16)) for i in range(0, len(hexstr), 2))
    except Exception:
        return ""


def _page_emails(page) -> set[str]:
    emails = set(_EMAIL_RE.findall(page.inner_text("body")[:30000]))
    try:
        for m in page.evaluate("() => Array.from(document.querySelectorAll('a[href^=\"mailto:\"]')).map(a => a.getAttribute('href'))") or []:
            emails.update(_EMAIL_RE.findall(m))
    except Exception:
        pass
    try:
        for h in page.evaluate("() => Array.from(document.querySelectorAll('[data-cfemail]')).map(e => e.getAttribute('data-cfemail'))") or []:
            d = _cf_decode(h)
            if "@" in d:
                emails.add(d)
    except Exception:
        pass
    return emails


def _deep_walk(browser, domain: str, max_pages: int, budget_seconds: int, stop_fn=None,
               start_url: str | None = None) -> list[dict]:
    from urllib.parse import urlparse

    recs: list[dict] = []
    dom_host = domain.split(":")[0].lower()
    dstart = time.time()
    ctx = browser.new_context()
    seen: set[str] = set()
    queue = [start_url or f"https://{domain}/"]
    pages = 0
    try:
        while queue and pages < max_pages and (time.time() - dstart) < budget_seconds:
            if stop_fn is not None and stop_fn():
                break
            url = queue.pop(0)
            path = urlparse(url).path or "/"
            host = (urlparse(url).hostname or "").lower()
            if url in seen or any(path.startswith(p) for p in _SKIP_PREFIXES):
                continue
            if not (host == dom_host or host.endswith("." + dom_host)):
                continue
            seen.add(url)
            rec = {"domain": domain, "url": url, "ts": time.time(), "attempts": 0, "errors": []}
            for attempt in (1, 2):
                rec["attempts"] = attempt
                page = ctx.new_page()
                try:
                    page.set_default_timeout(20_000)
                    resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                    page.wait_for_timeout(1200)
                    rec.update({"status": resp.status if resp else None, "title": page.title(),
                                "emails": sorted(_page_emails(page)), "final_url": page.url, "ts": time.time()})
                    try:
                        links = page.evaluate("() => Array.from(document.querySelectorAll('a[href]')).map(a => a.href)") or []
                    except Exception:
                        links = []
                    cands = []
                    for href in links:
                        hh = (urlparse(href).hostname or "").lower()
                        pp = urlparse(href).path or "/"
                        if (hh == dom_host or hh.endswith("." + dom_host)) and href not in seen:
                            if not is_asset_url(href):
                                cands.append((0 if _START_RE.search(pp) else 1, href))
                    cands.sort(key=lambda x: x[0])
                    for _, href in cands[:20]:
                        if href not in queue:
                            queue.append(href)
                    break
                except Exception as e:
                    rec["errors"].append(str(e)[:200])
                finally:
                    try:
                        page.close()
                    except Exception:
                        pass
            if rec.get("errors") and "emails" not in rec:
                rec["error"] = rec["errors"][-1]
            recs.append(rec)
            pages += 1
    finally:
        ctx.close()
    return recs


_BROWSER_CM = None


def _init_browser_worker() -> None:
    global _BROWSER, _BROWSER_CM
    from camoufox.sync_api import Camoufox

    _BROWSER_CM = Camoufox(headless=True, humanize=True, os="linux", locale="en-US")
    _BROWSER = _BROWSER_CM.__enter__()


def _reset_browser() -> None:
    global _BROWSER, _BROWSER_CM
    try:
        if _BROWSER_CM is not None:
            _BROWSER_CM.__exit__(None, None, None)
    except Exception:
        pass
    _BROWSER_CM = None
    _init_browser_worker()


def _closed(recs: list[dict]) -> bool:
    return any("has been closed" in (r.get("error") or "") for r in recs)


def _pool_deep(task) -> list[dict]:
    import os

    domain, max_pages, budget = task[:3]
    start_url = task[3] if len(task) > 3 else None
    try:
        recs = _deep_walk(_BROWSER, domain, max_pages, budget, None, start_url)
    except Exception as e:
        recs = [{"domain": domain, "url": f"https://{domain}/", "attempts": 2,
                 "errors": [str(e)[:200]], "error": str(e)[:200], "emails": []}]
    if _closed(recs):
        _reset_browser()
        try:
            recs = _deep_walk(_BROWSER, domain, max_pages, budget, None, start_url)
        except Exception:
            pass
    for rec in recs:
        rec["worker"] = os.getpid()
    return recs


class MegaCrawler:
    """Wraps the httpx engine + browser-lane queue consumption.

    The browser lane runs in-process when camoufox is importable
    (VM venv), otherwise pages accumulate in browser_queue.jsonl for
    browser_worker_vm.py. Either way the frontier/graph are shared.
    """

    def __init__(self, cfg: CrawlConfig, stop_event: threading.Event | None = None,
                 cc_seed_urls: dict[str, list[str]] | None = None,
                 use_browser_lane: bool = True):
        self.cfg = cfg
        self.stop_event = stop_event or threading.Event()
        self.engine = Crawler(cfg, stop_event=self.stop_event, cc_seed_urls=cc_seed_urls)
        self.use_browser_lane = use_browser_lane
        self._clone_done: set[str] = set()  # orgs already mined this process (clone lane memo)
        self._browser_results = cfg.out_path("browser_results.jsonl")

    # -- browser lane ------------------------------------------------------
    def _browser_lane_available(self) -> bool:
        if not self.use_browser_lane:
            return False
        try:
            import camoufox  # noqa: F401
            return True
        except Exception:
            return False

    def _browser_pool(self, n: int):
        import multiprocessing as mp

        return mp.get_context("fork").Pool(processes=n, initializer=_init_browser_worker)

    def _deposit_rec(self, rec: dict) -> None:
        if self.engine.graph is None:
            return
        src = rec.get("final_url") or rec.get("url", "")
        for em in rec.get("emails", []) or []:
            if is_junk_email(em):
                continue
            if _reclassify(em, self.engine.seed_domains or set()) in ("generic", "placeholder"):
                continue
            try:
                self.engine.graph.add_edge("page", src, "found_on", "email", em, src)
            except Exception:
                pass

    def _record_failures(self, lane: str, rec: dict) -> None:
        errs = rec.get("errors") or ([rec["error"]] if rec.get("error") else [])
        for i, err in enumerate(errs, 1):
            entry = {"ts": time.time(), "lane": lane, "domain": rec.get("domain", ""),
                     "url": rec.get("url", ""), "attempt": i, "error": str(err)[:300]}
            try:
                with open(self.cfg.out_path("failures.jsonl"), "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry) + "\n")
            except Exception:
                pass
            log.warning("%s failed %s attempt=%d: %s", lane, rec.get("url", ""), i, str(err)[:160])

    def drain_browser_lane(self, max_pages: int = 20) -> dict:
        """Render queued JS pages in fresh contexts; append results.

        Returns stats; never raises (browser failures are recorded).
        """
        stats = {"queued": 0, "rendered": 0, "emails": 0, "errors": 0}
        queue_path = self.cfg.out_path("browser_queue.jsonl")
        if not queue_path.exists():
            return stats
        lines = [l for l in queue_path.read_text(errors="ignore").splitlines() if l.strip()]
        stats["queued"] = len(lines)
        if not lines:
            return stats
        if not self._browser_lane_available():
            log.info("browser lane unavailable (camoufox not importable); %d pages stay queued", len(lines))
            return stats
        try:
            from camoufox.sync_api import Camoufox
        except Exception as e:  # noqa: BLE001
            log.warning("browser lane import failed: %s", e)
            return stats

        targets = []
        remaining = []
        skipped_assets = 0
        skipped_dead = 0
        seen_urls: set[str] = set()
        for line in lines:
            try:
                t = json.loads(line)
            except Exception:
                remaining.append(line)
                continue
            url = t.get("url", "")
            if is_asset_url(url):
                skipped_assets += 1
                continue
            if (t.get("reason", "").startswith("fetch_failed:404")
                    or t.get("reason", "").startswith("fetch_failed:401")
                    or t.get("reason", "").startswith("fetch_failed:406")):
                skipped_dead += 1
                continue
            if url in seen_urls:
                continue
            seen_urls.add(url)
            if len(targets) < max_pages:
                targets.append(t)
            else:
                remaining.append(line)
        stats["skipped_assets"] = skipped_assets
        stats["skipped_dead"] = skipped_dead
        workers = max(1, int(getattr(self.cfg, "browser_workers", 1) or 1))
        per_target: list[list[dict]] = []
        if workers > 1 and len(targets) > 3 and not self.stop_event.is_set():
            try:
                tasks = [(t.get("domain", ""), 6, 90, t.get("url", "")) for t in targets]
                with self._browser_pool(min(workers, len(targets))) as pool:
                    per_target = pool.map(_pool_deep, tasks)
            except Exception as e:
                log.warning("browser lane pool failed (%s); falling back to sequential", e)
                per_target = []
        processed_urls: set[str] = set()
        if not per_target:
            with Camoufox(headless=True, humanize=True, os="linux", locale="en-US") as browser:
                for t in targets:
                    if self.stop_event.is_set():
                        break
                    processed_urls.add(t.get("url", ""))
                    try:
                        recs = _deep_walk(browser, t.get("domain", ""), 6, 90,
                                          self.stop_event.is_set, t.get("url", "") or None)
                    except Exception as e:
                        recs = [{"domain": t.get("domain", ""), "url": t.get("url", ""), "attempts": 2,
                                 "errors": [str(e)[:200]], "error": str(e)[:200], "emails": []}]
                    per_target.append(recs)
        with open(self._browser_results, "a", encoding="utf-8") as fh:
            for recs in per_target:
                for rec in recs:
                    if rec.get("error"):
                        stats["errors"] += 1
                        self._record_failures("browser", rec)
                    else:
                        stats["rendered"] += 1
                        stats["emails"] += len(rec.get("emails", []) or [])
                        self._deposit_rec(rec)
                    rec.pop("final_url", None)
                    fh.write(json.dumps(rec) + "\n")
                    fh.flush()
        if per_target:
            processed_urls = {t.get("url", "") for t in targets}
        with self.engine._write_lock:
            current_lines = queue_path.read_text(errors="ignore").splitlines() if queue_path.exists() else remaining
            final_lines = []
            for line in current_lines:
                if not line.strip():
                    continue
                try:
                    u = json.loads(line).get("url", "")
                except Exception:
                    final_lines.append(line)
                    continue
                if u not in processed_urls:
                    final_lines.append(line)
            remaining = final_lines
            queue_path.write_text("\n".join(remaining) + ("\n" if remaining else ""), encoding="utf-8")
        log.info("browser lane: rendered=%d emails=%d errors=%d skipped_assets=%d skipped_dead=%d remaining=%d",
                 stats["rendered"], stats["emails"], stats["errors"], skipped_assets, skipped_dead, len(remaining))
        return stats

    # -- clone lane (full clones, mined locally, same graph) --------------
    def _clone_lane(self, orgs: list[str]) -> dict:
        """Full-clone + git-log + header-sweep mining INSIDE the mega crawler.

        This is the codified clone_mine lane: one listing call per org
        (known-repos fallback on API failure), full clones under the
        output dir (never /tmp), mined, then deleted. Deposits go to
        the shared graph.db via the engine's GraphDB handle.
        """
        pass  # github_intel: global shim

        stats = {"orgs": len(orgs), "repos": 0, "commit_emails": 0, "header_emails": 0, "errors": 0}
        if self.engine.graph is None:
            return stats
        clones_root = self.cfg.out_path("clones")
        clones_root.mkdir(parents=True, exist_ok=True)
        for org in orgs:
            if org.lower() in self._clone_done:
                continue  # already mined this process; re-cloning identical orgs every cycle wastes ~100s/cycle
            org_root = clones_root / org
            org_root.mkdir(parents=True, exist_ok=True)
            try:
                result = github_intel.collect_org_clone(
                    self.engine.graph, org, max_repos=12, cleanup=True, header_sweep=True,
                    seed_domains=self.engine.seed_domains or None)
                self._clone_done.add(org.lower())
            except Exception as e:  # noqa: BLE001 - lane failure must not kill the mega cycle
                log.warning("clone lane org %s failed: %s", org, e)
                stats["errors"] += 1
                continue
            for repo_stats in result.get("repos", []):
                stats["repos"] += 1
                stats["commit_emails"] += int(repo_stats.get("commit_emails", 0) or 0)
                stats["header_emails"] += int(repo_stats.get("header_emails", 0) or 0)
            try:
                org_root.rmdir()
            except Exception:
                pass
            if self.stop_event.is_set():
                break
        return stats

    # -- deep lane (Camoufox site walks, the old deep_crawler, inside mega) --
    def deep_walk_domains(self, domains: list[str], max_pages: int = 15,
                          budget_seconds: int = 180) -> dict:
        """Browser-rendered BFS per domain: the former deep_crawler lane,
        now depositing into the shared graph/frontier (never /tmp:
        clones/state live under the output dir)."""
        stats = {"domains": 0, "pages": 0, "emails": 0, "errors": 0}
        if not self._browser_lane_available():
            log.info("deep lane unavailable (camoufox missing); skipping %d domains", len(domains))
            return stats
        from camoufox.sync_api import Camoufox

        results_path = self.cfg.out_path("deep_results.jsonl")
        workers = max(1, int(getattr(self.cfg, "browser_workers", 1) or 1))
        per_domain: list[list[dict]] = []
        if workers > 1 and len(domains) > 1 and not self.stop_event.is_set():
            try:
                tasks = [(d, max_pages, budget_seconds) for d in domains]
                with self._browser_pool(min(workers, len(domains))) as pool:
                    per_domain = pool.map(_pool_deep, tasks)
            except Exception as e:
                log.warning("deep lane pool failed (%s); falling back to sequential", e)
                per_domain = []
        if not per_domain:
            with Camoufox(headless=True, humanize=True, os="linux", locale="en-US") as browser:
                for domain in domains:
                    if self.stop_event.is_set():
                        break
                    try:
                        per_domain.append(_deep_walk(browser, domain, max_pages, budget_seconds,
                                                     self.stop_event.is_set))
                    except Exception as e:
                        rec = {"domain": domain, "url": f"https://{domain}/", "attempts": 2,
                               "errors": [str(e)[:200]], "error": str(e)[:200], "emails": []}
                        per_domain.append([rec])
                        self._record_failures("deep", rec)
        with open(results_path, "a", encoding="utf-8") as fh:
            for recs in per_domain:
                stats["domains"] += 1
                for rec in recs:
                    stats["pages"] += 1
                    if rec.get("error"):
                        stats["errors"] += 1
                        self._record_failures("deep", rec)
                    else:
                        stats["emails"] += len(rec.get("emails", []) or [])
                        self._deposit_rec(rec)
                    rec.pop("final_url", None)
                    fh.write(json.dumps(rec) + "\n")
                    fh.flush()
        return stats

    # -- one orchestration cycle -------------------------------------------
    def run_cycle(self, domains: list[str], clone_orgs: list[str] | None = None,
                  deep_domains: list[str] | None = None) -> dict:
        stats: dict = {"emails": 0}
        drain_box: dict = {}

        def _drain_bg() -> None:
            try:
                drain_box["stats"] = self.drain_browser_lane(max_pages=150)
            except Exception as e:  # noqa: BLE001
                drain_box["error"] = str(e)[:200]

        drain_thread = None
        if self._browser_lane_available():
            drain_thread = threading.Thread(target=_drain_bg, daemon=True)
            drain_thread.start()
        else:
            stats["browser"] = {"queued_only": True}
        summaries = self.engine.crawl_domains(domains)
        if drain_thread is not None:
            drain_thread.join()
            if "stats" in drain_box:
                stats["browser"] = drain_box["stats"]
                stats["emails"] += drain_box["stats"].get("emails", 0)
            else:
                stats["browser"] = {"error": drain_box.get("error", "unknown")}
        stats["domains"] = len(summaries)
        stats["pages"] = sum(s.pages for s in summaries)
        stats["emails"] += sum(len(s.emails) for s in summaries)
        if self.cfg.clone_lane and clone_orgs:
            try:
                cstats = self._clone_lane(clone_orgs)
                stats["clone_lane"] = cstats
                stats["emails"] += cstats.get("commit_emails", 0) + cstats.get("header_emails", 0)
            except Exception as e:  # noqa: BLE001 - supervisor rule: lane dies, crawler lives
                log.warning("clone lane failed: %s", e)
                stats["clone_lane"] = {"error": str(e)[:200]}
        if getattr(self.cfg, "deepen_pass", False):
            yielding = [s.domain for s in sorted(
                (s for s in summaries if s.emails and not s.skipped_done),
                key=lambda s: -len(s.emails))[:30]]
            if yielding:
                log.info("deepen pass: re-walking %d yielding domains (max_pages=%d depth=%d)",
                         len(yielding), self.cfg.deepen_max_pages, self.cfg.deepen_max_depth)
                for d in yielding:
                    self.engine.frontier.reopen_domain(d)
                old_pages, old_depth = self.cfg.max_pages_per_domain, self.cfg.max_depth
                try:
                    self.cfg.max_pages_per_domain = self.cfg.deepen_max_pages
                    self.cfg.max_depth = self.cfg.deepen_max_depth
                    summaries2 = self.engine.crawl_domains(yielding)
                finally:
                    self.cfg.max_pages_per_domain, self.cfg.max_depth = old_pages, old_depth
                stats["deepen"] = {"domains": len(summaries2),
                                   "pages": sum(s.pages for s in summaries2),
                                   "emails": sum(len(s.emails) for s in summaries2)}
                stats["pages"] += stats["deepen"]["pages"]
                stats["emails"] += stats["deepen"]["emails"]
                summaries = summaries + summaries2
        if deep_domains:
            try:
                dstats = self.deep_walk_domains(
                    deep_domains, max_pages=self.cfg.deep_max_pages,
                    budget_seconds=self.cfg.domain_time_budget * 2)
                stats["deep_lane"] = dstats
                stats["emails"] += dstats.get("emails", 0)
            except Exception as e:  # noqa: BLE001 - supervisor rule: lane dies, crawler lives
                log.warning("deep lane failed: %s", e)
                stats["deep_lane"] = {"error": str(e)[:200]}
        if self.engine.graph is not None:
            stats["graph"] = self.engine.graph.stats()
        stats["frontier"] = self.engine.frontier.stats()
        try:
            with self.engine._write_lock:
                self.engine._checkpoint_locked()
        except Exception as e:  # noqa: BLE001
            log.warning("post-lane checkpoint failed (continuing): %s", e)
        log.info("mega cycle: %s", stats)
        return stats

    def pending_domains(self, domains: list[str], cap: int | None = None) -> list[str]:
        self.engine.frontier.register_domains(domains)
        pending = [d for d in domains if not self.engine.frontier.is_done(d)]
        return pending[:cap] if cap else pending

    def close(self) -> None:
        self.engine.close()

# ======================================================================
# SECTION: cli/cli.py
# ======================================================================

"""Command-line front end for the internship lead crawler.

Examples:
  # one bounded pass over project-file seeds
  python3 -m crawler.cli --from-project --workers 16 --max-pages 10 --max-domains 40

  # continuous mode (rebuild seeds each cycle, resume via SQLite frontier)
  python3 -m crawler.cli --from-project --continuous --cycle-sleep 300

  # explicit domain list
  python3 -m crawler.cli --domains-file domains.txt --workers 24

Stop a run gracefully: touch <out-dir>/STOP or send SIGINT/SIGTERM.
Results append to <out-dir>/results.jsonl; JS-empty pages go to
<out-dir>/browser_queue.jsonl for the Camoufox worker on the VM.
"""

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
    p.add_argument("--browser-workers", type=int, default=None, dest="browser_workers",
                   help="parallel Camoufox processes for browser/deep lanes (default 3)")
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
    if getattr(args, "browser_workers", None):
        cfg.browser_workers = args.browser_workers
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

_cli_main = main  # console section below overrides `main`
_cli_build_parser = build_parser

# ======================================================================
# SECTION: cli/stats.py
# ======================================================================

"""Stats, emails and tree commands: assessment without raw SQL."""

import json
import sqlite3
import sys
import time
from pathlib import Path



def _default_out_dir() -> Path:
    return PROJECT_ROOT / "leads" / "crawl-output"


def _read_stats(out_dir: Path) -> dict:
    stats: dict = {"out_dir": str(out_dir)}
    frontier = out_dir / "frontier.db"
    if frontier.exists():
        try:
            c = sqlite3.connect(frontier)
            stats["frontier"] = {
                "domains": dict(c.execute("SELECT status,COUNT(*) FROM domains GROUP BY status").fetchall()),
                "visited_urls": c.execute("SELECT COUNT(*) FROM visited").fetchone()[0],
            }
        except Exception as e:  # noqa: BLE001
            stats["frontier_error"] = str(e)[:160]
    graph = out_dir / "graph.db"
    if graph.exists():
        try:
            c = sqlite3.connect(graph)
            email_kinds: dict[str, int] = {}
            for (props,) in c.execute("SELECT props FROM nodes WHERE kind='email'"):
                k = json.loads(props or "{}").get("kind", "unclassified")
                email_kinds[k] = email_kinds.get(k, 0) + 1
            stats["graph"] = {
                "nodes_by_kind": dict(c.execute("SELECT kind,COUNT(*) FROM nodes GROUP BY kind").fetchall()),
                "edges": c.execute("SELECT COUNT(*) FROM edges").fetchone()[0],
                "email_kinds": email_kinds,
            }
        except Exception as e:  # noqa: BLE001
            stats["graph_error"] = str(e)[:160]
    # lane output files + last reorganisation (so assessment never needs raw SQL)
    files: dict[str, int] = {}
    for name in ("results.jsonl", "deep_results.jsonl", "browser_results.jsonl", "browser_queue.jsonl", "failures.jsonl"):
        p = out_dir / name
        if p.exists():
            files[name] = sum(1 for l in p.read_text(errors="ignore").splitlines() if l.strip())
    if files:
        stats["files"] = files
    reorg = out_dir / "reorg-report.json"
    if reorg.exists():
        try:
            rep = json.loads(reorg.read_text(errors="ignore"))
            rep["age_seconds"] = round(time.time() - float(rep.get("ts", 0)), 1)
            stats["reorganise"] = rep
        except Exception:
            pass
    results = out_dir / "results.jsonl"
    if results.exists():
        kinds: dict[str, int] = {}
        pages = 0
        domains_with_emails: set[str] = set()
        for line in results.read_text(errors="ignore").splitlines():
            if not line.strip():
                continue
            pages += 1
            try:
                rec = json.loads(line)
            except Exception:
                continue
            for hit in rec.get("emails", []) or []:
                k = hit.get("kind", "?") if isinstance(hit, dict) else "?"
                kinds[k] = kinds.get(k, 0) + 1
                if rec.get("domain"):
                    domains_with_emails.add(rec["domain"])
        stats["results"] = {"pages": pages, "email_kinds": kinds,
                            "domains_with_emails": len(domains_with_emails)}
    disc = PROJECT_ROOT / "leads" / "discovered-domains.tsv"
    if disc.exists():
        stats["discovered_domains"] = sum(1 for l in disc.read_text(errors="ignore").splitlines() if l.strip())
    state = out_dir / "state.json"
    if state.exists():
        try:
            stats["state"] = json.loads(state.read_text(errors="ignore"))
        except Exception:
            pass
    pid_file = out_dir / "crawler.pid"
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            import os
            os.kill(pid, 0)
            stats["crawler_pid"] = pid
            stats["crawler_running"] = True
        except Exception:
            stats["crawler_running"] = False
    return stats


def cmd_emails(args) -> int:
    """List graph emails with kind + provenance (replaces ad-hoc SQL).
    --random N samples N randomly; otherwise first N by address."""
    import random

    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    db = out_dir / "graph.db"
    if not db.exists():
        print(f"emails: no graph.db at {db}", file=sys.stderr)
        return 1
    c = sqlite3.connect(db)
    rows = c.execute("SELECT id,label,props FROM nodes WHERE kind='email'").fetchall()
    want = (args.kind or "all").lower()
    picked = []
    for nid, label, props in rows:
        kind = json.loads(props or "{}").get("kind", "unclassified")
        if want == "all" or kind == want:
            picked.append((nid, label, kind))
    print(f"# {len(picked)} emails matching kind={want} (graph total {len(rows)})")
    if args.random:
        picked = random.sample(picked, min(args.random, len(picked)))
    else:
        picked = sorted(picked, key=lambda r: r[1])[: args.limit or 20]
    for nid, label, kind in picked:
        src = c.execute("SELECT source FROM edges WHERE dst=? LIMIT 1", (nid,)).fetchone()
        print(f"{label}\t{kind}\t{src[0] if src else '-'}")
    return 0


def _tree_nodes(out_dir: Path, domain: str) -> list[dict]:
    import urllib.parse

    reg = domain.lower().removeprefix("www.").rstrip("/")
    if "." in reg:
        reg = ".".join(reg.split(".")[-2:])

    def host_of(u: str) -> str:
        return (urllib.parse.urlparse(u).hostname or "").lower()

    def own(rec_domain: str, url: str) -> bool:
        if rec_domain and (rec_domain == domain or rec_domain.removeprefix("www.") == reg):
            return True
        h = host_of(url)
        return h == reg or h.endswith("." + reg)

    nodes: dict[str, dict] = {}
    results = out_dir / "results.jsonl"
    if results.exists():
        for line in results.read_text(errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            url = r.get("final_url") or r.get("url", "")
            if not url or not own(r.get("domain", ""), url):
                continue
            mails = [e.get("email", "") for e in (r.get("emails") or []) if isinstance(e, dict)]
            nodes[url] = {"url": url, "depth": int(r.get("depth", 0) or 0), "emails": mails,
                          "src": "http", "ts": float(r.get("ts", 0) or 0), "queued": False}
    for fname, src in (("browser_results.jsonl", "browser"), ("deep_results.jsonl", "deep")):
        f = out_dir / fname
        if not f.exists():
            continue
        for line in f.read_text(errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            url = r.get("url", "")
            if not url or url in nodes or not own(r.get("domain", ""), url):
                continue
            depth = len([p for p in urllib.parse.urlparse(url).path.split("/") if p])
            nodes[url] = {"url": url, "depth": depth, "emails": list(r.get("emails") or []),
                          "src": src, "ts": float(r.get("ts", 0) or 0), "queued": False}
    qdb = out_dir / "frontier.db"
    if qdb.exists():
        try:
            c = sqlite3.connect(qdb)
            for url, depth in c.execute(
                    "SELECT url, depth FROM queued_urls WHERE domain=? OR domain=?", (domain, reg)):
                if url not in nodes:
                    nodes[url] = {"url": url, "depth": int(depth or 0), "emails": [],
                                  "src": "queued", "ts": 0.0, "queued": True}
                else:
                    nodes[url]["queued"] = True
        except Exception:
            pass
    return sorted(nodes.values(), key=lambda n: (n["depth"], n["ts"], n["url"]))


def cmd_tree(args) -> int:
    import html as html_lib
    import urllib.parse

    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    nodes = _tree_nodes(out_dir, args.domain)
    if not nodes:
        print(f"tree: no walk recorded for {args.domain} in {out_dir}")
        return 0
    max_depth = max(n["depth"] for n in nodes)

    def label(n: dict) -> str:
        p = urllib.parse.urlparse(n["url"])
        path = p.path or "/"
        lab = path if n["url"].count("/") > 2 else n["url"]
        if n["emails"]:
            lab += "  [" + ", ".join(n["emails"]) + "]"
        if n["queued"]:
            lab += "  (queued)"
        return lab

    if args.html:
        parts = ["<!doctype html><meta charset=utf-8><title>Walk tree: "
                 + html_lib.escape(args.domain) + "</title>",
                 "<style>body{font:13px/1.5 monospace;margin:16px}li{margin:2px 0}"
                 ".q{opacity:.55;border:1px dashed #999;padding:0 4px}"
                 ".m{color:#06c}.p{color:#070;font-weight:bold}details{margin-left:14px}</style>",
                 f"<h3>{html_lib.escape(args.domain)}: {len(nodes)} pages, max depth {max_depth}</h3>"]
        open_lvl = 0
        parts.append("<ul>")
        for n in nodes:
            lvl = min(n["depth"], open_lvl + 1) if open_lvl else 0
            if lvl > open_lvl:
                parts.append("<ul>")
            elif lvl < open_lvl:
                parts.append("</ul>" * (open_lvl - lvl))
            open_lvl = lvl
            cls = " class=q" if n["queued"] else ""
            mail = f' <span class=m>{html_lib.escape(", ".join(n["emails"]))}</span>' if n["emails"] else ""
            parts.append(f'<li title="{html_lib.escape(n["url"])}"{cls}>'
                         f'{html_lib.escape(label(n).split("  [")[0])}{mail} '
                         f'<span class=p>[{html_lib.escape(n["src"])} d{n["depth"]}]</span></li>')
        parts.append("</ul>" * (open_lvl + 1))
        Path(args.html).write_text("\n".join(parts), encoding="utf-8")
        print(f"tree: wrote {args.html} ({len(nodes)} pages, max depth {max_depth})")
        return 0
    print(f"{args.domain}: {len(nodes)} pages, max depth {max_depth}")
    for n in nodes:
        src = "queued" if n["queued"] and n["src"] == "queued" else n["src"]
        print("  " * n["depth"] + f"[{src} d{n['depth']}] {label(n)}")
    return 0


def cmd_stats(args) -> int:
    print(json.dumps(_read_stats(Path(args.out_dir) if args.out_dir else _default_out_dir()), indent=2))
    return 0

# ======================================================================
# SECTION: cli/ops.py
# ======================================================================

"""Stop and self-update commands."""

import json
import sys
import time
from pathlib import Path

pass  # _default_out_dir: global


def _pid_alive(pid: int) -> bool:
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # zombie counts as dead (kill(pid, 0) still succeeds on zombies)
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[-1].split()[0]
        return state != "Z"
    except Exception:
        return True


def cmd_stop(args) -> int:
    import os
    import signal

    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "STOP").touch()
    try:
        pid = int((out_dir / "crawler.pid").read_text().strip())
    except Exception:
        print(f"stop requested ({out_dir}/STOP); no running walker found")
        return 0
    if not _pid_alive(pid):
        print(f"stop requested ({out_dir}/STOP); walker pid={pid} not running")
        return 0
    grace = 0 if getattr(args, "force", False) else int(getattr(args, "timeout", 30) or 30)
    if grace > 0:
        print(f"stopping walker pid={pid} (SIGTERM, grace {grace}s)")
        os.kill(pid, signal.SIGTERM)
        for _ in range(grace * 2):
            time.sleep(0.5)
            if not _pid_alive(pid):
                print(f"walker pid={pid} stopped")
                return 0
    print(f"walker pid={pid} still alive; escalating to SIGKILL (process group)")
    try:
        os.killpg(pid, signal.SIGKILL)
    except Exception:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    for _ in range(20):
        time.sleep(0.5)
        if not _pid_alive(pid):
            print(f"walker pid={pid} killed")
            return 0
    print(f"walker pid={pid} still alive after SIGKILL", file=sys.stderr)
    return 1


def _pkg_root() -> Path | None:
    """Package root (dir containing src/leadcrawler), or the single file's dir."""
    here = Path(__file__).resolve()
    if here.name == "leadcrawler.py":
        return here.parent
    for p in here.parents:
        if (p / "src" / "leadcrawler").is_dir():
            return p
    return None


def _latest_sha(repo: str, branch: str) -> str | None:
    import subprocess
    import urllib.request

    try:
        req = urllib.request.Request(
            f"https://api.github.com/repos/{repo}/commits/{branch}",
            headers={"User-Agent": "walkcroc-update", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return str(json.load(r)["sha"])
    except Exception:
        pass  # fall through to ls-remote (403s are routine, not fatal)
    out = subprocess.run(
        ["git", "ls-remote", f"https://github.com/{repo}.git", f"refs/heads/{branch}"],
        capture_output=True, text=True, timeout=60)
    sha = out.stdout.split()[0] if out.returncode == 0 and out.stdout.split() else None
    if sha:
        return sha
    raise RuntimeError(f"ls-remote failed rc={out.returncode}: {out.stderr.strip()[:160]}")


def _walker_restart(out_dir: Path) -> bool:
    """SIGTERM the running walker (crawler.pid), relaunch with its original
    cmdline (read from /proc before the kill). Returns True if relaunched."""
    import os
    import subprocess

    pid_file = out_dir / "crawler.pid"
    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, 0)
    except Exception:
        print(f"no running walker found at {pid_file}; nothing to restart")
        return False
    try:
        cmdline = [p.decode() for p in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if p]
    except Exception:
        cmdline = []
    orig_env = dict(os.environ)
    try:
        for kv in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0"):
            if b"=" in kv:
                k, _, v = kv.partition(b"=")
                orig_env[k.decode()] = v.decode()
    except Exception:
        pass
    print(f"restarting walker pid={pid}: {' '.join(cmdline)[:160]}")
    os.kill(pid, 15)
    for _ in range(72):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(5)
    else:
        print(f"walker pid={pid} still running after SIGTERM+360s; not relaunching")
        return False
    if not cmdline:
        print("could not read walker cmdline; update installed, restart it manually")
        return False
    log_path = out_dir.parent / "mega.log"
    try:
        log_fh = open(log_path, "ab")  # noqa: SIM115 - intentionally leaked to the child
        subprocess.Popen(cmdline, stdout=log_fh, stderr=subprocess.STDOUT,
                         start_new_session=True, env=orig_env)
    except Exception as e:  # noqa: BLE001 - update already installed; relaunch failure must not crash the cmd
        print(f"relaunch failed ({type(e).__name__}: {e}); start the walker manually: {' '.join(cmdline)[:160]}")
        return False
    print(f"walker relaunched (log: {log_path})")
    return True


def cmd_update(args) -> int:
    """Self-update from GitHub (Logisite/walkcroc): --check compares the
    local .walkcroc-version stamp; a plain run downloads the branch tarball,
    compile-checks it, backs up src/, swaps it in, and (with --restart)
    relaunches the running walker with its original arguments."""
    import io
    import os
    import shutil
    import tarfile
    import urllib.request

    repo, branch = args.repo, args.branch
    root = _pkg_root()
    if root is None:
        print("update: cannot locate package root", file=sys.stderr)
        return 1
    single = Path(__file__).resolve().name == "leadcrawler.py"
    stamp_file = root / ".walkcroc-version"
    local_sha = stamp_file.read_text().strip() if stamp_file.exists() else "unknown"
    try:
        remote_sha = _latest_sha(repo, branch)
    except Exception as e:  # noqa: BLE001
        if args.check:
            print(f"update: cannot reach GitHub ({type(e).__name__}: {e})", file=sys.stderr)
            return 1
        # plain update: the API/ls-remote being down must not block the
        # download path (codeload has separate limits); stamp stays unknown
        print(f"update: version check failed ({type(e).__name__}), continuing with download")
        remote_sha = None
    print(f"local:  {local_sha}")
    print(f"remote: {remote_sha or 'unknown'} ({repo}@{branch})")
    if args.check:
        print("up-to-date" if remote_sha == local_sha else "update available")
        return 0
    if remote_sha is not None and remote_sha == local_sha and not args.force:
        print("already at latest; nothing to do (use --force to reinstall)")
        return 0
    ts = time.strftime("%Y%m%d%H%M%S")
    stage: Path | None = None
    try:
        if single:
            url = f"https://raw.githubusercontent.com/{repo}/{branch}/leadcrawler.py"
            with urllib.request.urlopen(urllib.request.Request(
                    url, headers={"User-Agent": "walkcroc-update"}), timeout=60) as r:
                text = r.read().decode("utf-8")
            compile(text, "leadcrawler.py", "exec")  # syntax-check before swap
            target = Path(__file__).resolve()
            shutil.copy2(target, target.with_name(f"leadcrawler.py.bak-{ts}"))
            tmp = target.with_name(f".leadcrawler.py.tmp-{ts}")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, target)  # atomic: a crash never leaves a truncated file
            print(f"single-file updated: {target} (backup leadcrawler.py.bak-{ts})")
        else:
            url = f"https://codeload.github.com/{repo}/tar.gz/refs/heads/{branch}"
            with urllib.request.urlopen(urllib.request.Request(
                    url, headers={"User-Agent": "walkcroc-update"}), timeout=120) as r:
                blob = r.read()
            prefix = f"{repo.split('/')[1]}-{branch}/"
            stage = root / f".update-stage-{ts}"
            stage.mkdir(parents=True)
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
                for m in tf.getmembers():
                    rel = m.name[len(prefix):] if m.name.startswith(prefix) else ""
                    if rel.startswith(("src/",)) or rel in ("leadcrawler.py", "build_singlefile.py", "pyproject.toml"):
                        tf.extract(m, stage, filter="data")
            staged = stage / prefix
            for py in staged.rglob("*.py"):  # compile-check the whole staged tree first
                compile(py.read_text(encoding="utf-8"), str(py), "exec")
            if (root / "src").exists():
                shutil.move(str(root / "src"), str(root / f"src.bak-{ts}"))
            shutil.move(str(staged / "src"), str(root / "src"))
            for name in ("leadcrawler.py", "build_singlefile.py", "pyproject.toml"):
                if (staged / name).exists():
                    shutil.copy2(staged / name, root / name)
            shutil.rmtree(stage, ignore_errors=True)
            for cache in (root / "src").rglob("__pycache__"):
                shutil.rmtree(cache, ignore_errors=True)
            print(f"package updated under {root} (backup src.bak-{ts})")
        stamp_file.write_text((remote_sha or f"unknown-{ts}") + "\n", encoding="utf-8")
    except Exception as e:  # noqa: BLE001 - failed update must leave the old code intact
        if stage is not None:
            shutil.rmtree(stage, ignore_errors=True)
        print(f"update failed, old code untouched: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    if args.restart:
        out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
        _walker_restart(out_dir)
    else:
        print("restart the walker to run the new code (or rerun with --restart)")
    return 0

# ======================================================================
# SECTION: cli/run.py
# ======================================================================

"""Crawl and mega runners."""


def cmd_mega(args) -> int:
    """One orchestrated crawler: httpx lane + Camoufox lane + intel + graph."""
    # --clone-lane / --clone-orgs are consumed here, rest passes to engine.
    mega_args = [a for a in (args.mega_args or [])]
    clone_orgs: list[str] = []
    clone_lane = False
    cleaned = []
    i = 0
    while i < len(mega_args):
        a = mega_args[i]
        if a == "--clone-lane":
            clone_lane = True
            i += 1
        elif a.startswith("--clone-orgs="):
            clone_orgs += [o.strip() for o in a.split("=", 1)[1].split(",") if o.strip()]
            i += 1
        elif a == "--clone-orgs" and i + 1 < len(mega_args):
            clone_orgs += [o.strip() for o in mega_args[i + 1].split(",") if o.strip()]
            i += 2
        else:
            cleaned.append(a)
            i += 1
    args.mega_args = cleaned
    pass  # load_config_from_env: global
    pass  # MegaCrawler: global
    engine_parser = _cli_build_parser  # apply_args/collect_domains: globals

    cfg = load_config_from_env()
    eargs = engine_parser().parse_args(args.mega_args or [])
    apply_args(cfg, eargs)
    cfg.ensure_dirs()
    import logging as _logging
    import signal as _signal
    import sys as _sys
    import threading as _threading
    import time as _time

    _logging.basicConfig(
        level=_logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[_logging.StreamHandler(_sys.stderr),
                  _logging.FileHandler(cfg.out_path(cfg.log_name), encoding="utf-8")],
    )
    log = _logging.getLogger("leadcrawler.mega")
    stop_event = _threading.Event()

    def _handler(signum, frame):  # noqa: ANN001 - signal signature
        log.info("signal %s: finishing current page, then stopping", signum)
        stop_event.set()

    _signal.signal(_signal.SIGINT, _handler)
    _signal.signal(_signal.SIGTERM, _handler)
    (cfg.out_path("crawler.pid")).write_text(str(__import__("os").getpid()))

    if clone_lane:
        cfg.clone_lane = True
    mega = MegaCrawler(cfg, stop_event=stop_event)
    try:
        cycle = 0
        while not stop_event.is_set() and not cfg.out_path(cfg.stop_name).exists():
            cycle += 1
            log.info("=== mega cycle %d ===", cycle)
            domains = collect_domains(eargs, cfg)
            if not domains:
                log.warning("collect_domains returned 0 domains (check INTERNSHIP_ROOT=%s); "
                            "scheduler scoping disabled this cycle", PROJECT_ROOT)
            mega.engine.seed_domains = {
                d.lower().split(":")[0].removeprefix("www.") for d in domains}
            pending = mega.pending_domains(domains, cap=eargs.max_domains)
            # deep lane walks this cycle's pending domains in the browser
            deep_domains: list[str] = list(pending) if cfg.deep_lane else []
            if not pending and eargs.continuous:
                log.info("no pending domains; sleeping")
            try:
                stats = mega.run_cycle(pending, clone_orgs=clone_orgs or None,
                                       deep_domains=deep_domains or None)
                log.info("mega cycle %d: %s", cycle, stats)
            except Exception:  # noqa: BLE001 - a dead cycle never kills the mega loop
                log.exception("mega cycle %d crashed; continuing", cycle)
            if not eargs.continuous:
                break
            waited = 0
            while waited < (eargs.cycle_sleep or 180) and not stop_event.is_set():
                if cfg.out_path(cfg.stop_name).exists():
                    break
                _time.sleep(min(5, (eargs.cycle_sleep or 180) - waited))
                waited += 5
    finally:
        mega.close()
    return 0


def cmd_crawl(args) -> int:
    engine_main = _cli_main

    # Everything after `crawl` belongs to the engine parser. REMAINDER can
    # also capture `--` itself; drop a leading separator if present.
    rest = list(args.crawl_args or [])
    if rest and rest[0] == "--":
        rest = rest[1:]
    return int(engine_main(rest))

# ======================================================================
# SECTION: cli/tools.py
# ======================================================================

"""Operator console: subcommand CLI over the engine + discovery + registry.

    leadcrawler crawl    [--from-project] [--domains-file F] [--domain D...]
    leadcrawler discover [--sources yc,hn,hn-show,outbound,crtsh,gh-trending]
    leadcrawler registry
    leadcrawler stats    [--out-dir DIR]
    leadcrawler emails   [--kind KIND] [--limit N] [--random N] [--out-dir DIR]
    leadcrawler tree     DOMAIN [--out-dir DIR] [--html FILE]
    leadcrawler explain
    leadcrawler stop     [--out-dir DIR]
    leadcrawler update   [--check] [--force] [--restart] [--out-dir DIR]

`crawl` forwards every flag to the engine CLI parser (see `--help` via
`leadcrawler crawl --help` after the subcommand). `discover` and
`registry` shell into the sibling scripts in tools/crawler/ so the
package stays self-contained. Exit codes: 0 ok, 130 stopped-by-signal,
2 usage/config error.
"""

import subprocess
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent


def cmd_explain(args) -> int:
    print(__doc__)
    print("Engine detail: `leadcrawler crawl --help`. Discovery/registry detail:")
    print("  python3 tools/crawler/discover_domains.py --help")
    print("  python3 tools/crawler/make_registry.py")
    print("Self-update: `leadcrawler update --check` (compare with GitHub),")
    print("  `leadcrawler update --restart` (download, swap, restart walker).")
    print("Full playbook: notes/how-to-update.md and notes/email-routes.md.")
    return 0


def cmd_registry(args) -> int:
    import subprocess
    return subprocess.call([sys.executable, str(TOOLS_DIR / "make_registry.py")])


def cmd_discover(args) -> int:
    import subprocess
    cmd = [sys.executable, str(TOOLS_DIR / "discover_domains.py"),
           "--sources", args.sources]
    if args.yc_batches != "all":
        cmd += ["--yc-batches", args.yc_batches]
    return subprocess.call(cmd)

# ======================================================================
# SECTION: cli/watch.py
# ======================================================================

"""Live walk view: behaviour-sliced worker panes, stdlib curses only."""

import json
import time
from collections import deque
from pathlib import Path

BEHAVIOURS = ("http", "browser", "deep", "clone")


class WatchState:
    def __init__(self, out_dir: Path):
        self.out_dir = Path(out_dir)
        self.offsets: dict[str, int] = {}
        self.http: dict[str, dict] = {}
        self.browser: dict[str, dict] = {}
        self.deep: dict[str, dict] = {}
        self.failures: deque[dict] = deque(maxlen=30)
        self.events: deque[str] = deque(maxlen=40)
        self.log_tail: deque[str] = deque(maxlen=30)
        self.started = time.time()

    def _read_new(self, name: str) -> list[dict]:
        import json as _j

        p = self.out_dir / name
        if not p.exists():
            return []
        off = self.offsets.get(name, 0)
        size = p.stat().st_size
        if size < off:
            off = 0
        out = []
        with open(p, "r", errors="ignore") as fh:
            fh.seek(off)
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(_j.loads(line))
                    except Exception:
                        pass
            self.offsets[name] = fh.tell() if size >= off else size
        return out

    def poll(self) -> None:
        now = time.time()
        for r in self._read_new("results.jsonl"):
            d = r.get("domain", "")
            if d:
                self.http[d] = {"url": r.get("final_url") or r.get("url", ""), "depth": r.get("depth", 0),
                                "emails": len(r.get("emails") or []), "ts": float(r.get("ts", now) or now)}
            for e in r.get("emails") or []:
                if isinstance(e, dict):
                    self.events.appendleft(f"http {d} +{e.get('email', '')}")
        for r in self._read_new("browser_results.jsonl"):
            w = str(r.get("worker") or r.get("domain") or "browser")
            self.browser[w] = {"url": r.get("url", ""), "emails": len(r.get("emails") or []),
                               "error": r.get("error", ""), "ts": float(r.get("ts", now) or now)}
            for e in r.get("emails") or []:
                self.events.appendleft(f"browser[{w}] +{e}")
        for r in self._read_new("deep_results.jsonl"):
            w = str(r.get("worker") or r.get("domain") or "deep")
            self.deep[w] = {"url": r.get("url", ""), "domain": r.get("domain", ""),
                            "emails": len(r.get("emails") or []), "error": r.get("error", ""),
                            "ts": float(r.get("ts", now) or now)}
            for e in r.get("emails") or []:
                self.events.appendleft(f"deep[{w}] +{e}")
        for r in self._read_new("failures.jsonl"):
            self.failures.appendleft(r)
            self.events.appendleft(f"FAIL {r.get('lane', '')} {r.get('url', '')} :: {str(r.get('error', ''))[:70]}")

    def workers(self, behaviour: str) -> list[dict]:
        now = time.time()
        if behaviour == "http":
            rows = [{"id": d, "label": d, "url": v["url"], "depth": v["depth"],
                     "emails": v["emails"], "age": now - v["ts"]} for d, v in self.http.items()]
        elif behaviour == "browser":
            rows = [{"id": k, "label": f"browser {k}", "url": v["url"], "depth": "-",
                     "emails": v["emails"], "age": now - v["ts"]} for k, v in self.browser.items()]
        elif behaviour == "deep":
            rows = [{"id": k, "label": f"deep {k}", "url": v["url"], "depth": "-",
                     "emails": v["emails"], "age": now - v["ts"]} for k, v in self.deep.items()]
        else:
            rows = []
            clones = self.out_dir / "clones"
            if clones.exists():
                for c in sorted(clones.iterdir()):
                    if c.is_dir():
                        rows.append({"id": c.name, "label": f"clone {c.name}", "url": str(c),
                                     "depth": "-", "emails": 0, "age": 0})
        return sorted(rows, key=lambda r: (r["age"], r["label"]))


def render_lines(state: WatchState, behaviour: str, selected: int, width: int, height: int,
                 header_right: str = "") -> list[str]:
    left_w = max(24, width // 3)
    rows: list[str] = []
    head = f" WalkCroc watch  [{behaviour}]"
    rows.append((head + " " * max(0, width - len(head) - len(header_right)) + header_right)[:width])
    rows.append("─" * width)
    sel_rows = state.workers(behaviour)
    left_lines = [f" {b}{'*' if b == behaviour else ' '} ({len(state.workers(b))})" for b in BEHAVIOURS]
    left_lines.append("")
    for i, r in enumerate(sel_rows[: height - 8]):
        mark = "▶" if i == selected else " "
        left_lines.append(f"{mark} {r['label'][:left_w - 4]}")
    detail = []
    if 0 <= selected < len(sel_rows):
        r = sel_rows[selected]
        detail.append(f"worker   {r['label']}")
        detail.append(f"url      {r['url']}")
        detail.append(f"depth    {r['depth']}   emails_here {r['emails']}   last {r['age']:.0f}s ago")
    else:
        detail.append("no worker selected")
    detail.append("")
    detail.append("recent events")
    for e in list(state.events)[:12]:
        detail.append(" " + e)
    if state.failures:
        detail.insert(4, f"failures {len(state.failures)} (latest first)")
    for i in range(max(len(left_lines), len(detail), height - 4)):
        lft = left_lines[i] if i < len(left_lines) else ""
        rgt = detail[i] if i < len(detail) else ""
        rows.append((lft.ljust(left_w) + "│" + rgt)[:width])
    rows.append("─" * width)
    rows.append(" q quit   tab/1-4 behaviour   up/k down/j select   space pause"[:width])
    return rows[:height]


def run_watch(out_dir: Path) -> int:
    import curses

    state = WatchState(out_dir)
    behaviour = "http"
    selected = 0
    paused = False

    def main(stdscr):
        nonlocal behaviour, selected, paused
        try:
            curses.curs_set(0)
        except Exception:
            pass
        stdscr.timeout(700)
        while True:
            if not paused:
                state.poll()
            h, w = stdscr.getmaxyx()
            rows_now = state.workers(behaviour)
            selected = max(0, min(selected, max(0, len(rows_now) - 1)))
            lines = render_lines(state, behaviour, selected, w, h)
            stdscr.erase()
            for y, line in enumerate(lines):
                try:
                    stdscr.addstr(y, 0, line[:w])
                except curses.error:
                    pass
            stdscr.refresh()
            ch = stdscr.getch()
            if ch in (ord("q"), 27):
                break
            elif ch == ord("\t"):
                behaviour = BEHAVIOURS[(BEHAVIOURS.index(behaviour) + 1) % len(BEHAVIOURS)]
                selected = 0
            elif ch in (ord("1"), ord("2"), ord("3"), ord("4")):
                behaviour = BEHAVIOURS[ch - ord("1")]
                selected = 0
            elif ch in (curses.KEY_UP, ord("k")):
                selected = max(0, selected - 1)
            elif ch in (curses.KEY_DOWN, ord("j")):
                selected += 1
            elif ch == ord(" "):
                paused = not paused
        return 0

    return curses.wrapper(main)


def cmd_watch(args) -> int:
    pass  # _default_out_dir: global

    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    import sys

    if not sys.stdout.isatty():
        st = WatchState(out_dir)
        st.poll()
        for line in render_lines(st, "http", 0, 100, 24):
            print(line)
        return 0
    return run_watch(out_dir)

# ======================================================================
# SECTION: cli/console.py
# ======================================================================

"""Operator console entry point: main() dispatch + subcommand registry."""

import argparse
import sys



def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="leadcrawler", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)

    pc = sub.add_parser("crawl", help="run the crawler (flags pass through to the engine)")
    pc.add_argument("crawl_args", nargs=argparse.REMAINDER)
    pc.set_defaults(func=cmd_crawl)

    pm = sub.add_parser("mega", help="ONE orchestrated crawler: httpx lane + Camoufox lane + intel + graph (flags = crawl flags)")
    pm.add_argument("mega_args", nargs=argparse.REMAINDER)
    pm.set_defaults(func=cmd_mega)

    pd = sub.add_parser("discover", help="append NEW domains (YC/HN/etc.) to leaders/discovered-domains.tsv")
    pd.add_argument("--sources", default="yc,hn", help="yc,hn,hn-show,outbound,crtsh,gh-trending")
    pd.add_argument("--yc-batches", default="all", help="'all' (2024-2026) or comma-separated slugs")
    pd.set_defaults(func=cmd_discover)

    pr = sub.add_parser("registry", help="regenerate leads/all-domains.txt from live state")
    pr.set_defaults(func=cmd_registry)

    ps = sub.add_parser("stats", help="frontier/graph (incl. email kinds)/results/reorg status as JSON")
    ps.add_argument("--out-dir", default=None)
    ps.set_defaults(func=cmd_stats)

    pt = sub.add_parser("tree", help="show the per-domain walk tree: depth, emails found, queued branches")
    pt.add_argument("domain")
    pt.add_argument("--out-dir", default=None)
    pt.add_argument("--html", default=None, help="also write a standalone HTML tree to this path")
    pt.set_defaults(func=cmd_tree)

    pem = sub.add_parser("emails", help="list graph emails with kind + provenance source")
    pem.add_argument("--kind", default="all", help="personal|personal_freemail|generic|third_party|placeholder|unclassified|all")
    pem.add_argument("--limit", type=int, default=20)
    pem.add_argument("--random", type=int, default=0, help="sample N at random instead of first N")
    pem.add_argument("--out-dir", default=None)
    pem.set_defaults(func=cmd_emails)

    pw = sub.add_parser("watch", help="live terminal view: workers sliced by behaviour (http/browser/deep/clone)")
    pw.add_argument("--out-dir", default=None)
    pw.set_defaults(func=cmd_watch)

    pe = sub.add_parser("explain", help="print usage docs")
    pe.set_defaults(func=cmd_explain)

    pst = sub.add_parser("stop", help="stop the walker: STOP file + SIGTERM, SIGKILL escalation after grace")
    pst.add_argument("--out-dir", default=None)
    pst.add_argument("--timeout", type=int, default=30, help="SIGTERM grace seconds before SIGKILL (default 30)")
    pst.add_argument("--force", action="store_true", help="SIGKILL immediately, no grace wait")
    pst.set_defaults(func=cmd_stop)

    pu = sub.add_parser("update", help="self-update from GitHub (download, compile-check, swap; --restart relaunches the walker)")
    pu.add_argument("--check", action="store_true", help="only compare local vs remote version")
    pu.add_argument("--force", action="store_true", help="reinstall even if already at latest")
    pu.add_argument("--restart", action="store_true", help="restart the running walker with its original arguments")
    pu.add_argument("--out-dir", default=None, help="walker output dir (for --restart pid lookup)")
    pu.add_argument("--repo", default="Logisite/walkcroc")
    pu.add_argument("--branch", default="main")
    pu.set_defaults(func=cmd_update)
    return p


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # `crawl` forwards everything after the subcommand verbatim to the
    # engine parser (its flags include --domain, --workers, ...).
    if argv and argv[0] == "crawl":
        engine_main = _cli_main

        return int(engine_main(argv[1:]))
    if argv and argv[0] == "mega":
        # cmd_mega consumes --clone-lane/--clone-orgs itself, rest -> engine.
        return int(cmd_mega(argparse.Namespace(mega_args=argv[1:])))
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130

if __name__ == "__main__":
    raise SystemExit(main())  # console main (last section wins)
