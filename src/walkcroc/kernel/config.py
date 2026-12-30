"""Configuration for the internship lead crawler.

All tunables live here so worker behaviour can be changed in one place:
concurrency, per-domain pacing, page/depth caps, retry policy, output
locations, and the polite-crawl defaults (robots respect, no proxy).

The crawler deliberately has **no proxy support enabled by default**: the
fleet runs with direct egress. A proxy URL may be supplied explicitly,
but nothing in this codebase routes through the local proxy from
Movement 16 unless the operator asks for it.
"""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(os.environ.get("INTERNSHIP_ROOT", "/root/projects/internship"))
DEFAULT_OUT_DIR = PROJECT_ROOT / "leads" / "crawl-output"


@dataclass
class CrawlConfig:
    """Runtime configuration for one crawl run."""

    # --- output locations (append-only; safe to resume into same dir) ---
    out_dir: Path = DEFAULT_OUT_DIR
    results_name: str = "results.jsonl"  # one JSON object per fetched page
    log_name: str = "crawler.log"
    db_name: str = "frontier.db"  # SQLite resume/dedupe state
    stop_name: str = "STOP"  # touch to stop gracefully

    # --- concurrency / pacing ---
    workers: int = 16  # domain-level worker threads
    delay_seconds: float = 0.8  # min delay between pages of same domain
    per_domain_concurrency: int = (
        1  # pages of one domain fetched in parallel (1 = sequential, polite)
    )

    # --- crawl shape ---
    max_pages_per_domain: int = 10
    max_depth: int = 2  # homepage=0, followed links=1, their links=2
    domain_time_budget: int = 120  # seconds per domain, hard cap
    max_domains_per_cycle: int = 40  # continuous mode batch size
    cycle_sleep_seconds: int = 300  # pause between continuous cycles

    # --- activity windows ---
    timezone: str = "UTC"  # calendar day used by stats/watch windows

    # --- fetch policy ---
    timeout_seconds: float = 25.0
    max_bytes: int = 2_000_000  # response size cap per page
    pdf_max_pages: int = 50  # pages of a PDF to extract text from
    scrape_timeout_seconds: float = 60.0  # bound for one /api/scrape call
    scrape_allow_private: bool = (
        False  # allow /api/scrape loopback/private targets (SSRF guard)
    )
    max_retries: int = 2  # on 429/5xx/timeout
    backoff_base: float = 1.0  # seconds; exponential with jitter in fetcher
    respect_robots: bool = True
    user_agent: str = (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36 internship-lead-crawler/1.0"
    )
    proxy_url: str | None = None  # deliberately unused unless set

    # --- seed discovery sources ---
    seed_discovery_sources: list[str] = field(default_factory=lambda: ["github_repos"])
    seeds_window_from: str = ""
    seeds_window_to: str = ""
    seeds_max_per_source_per_cycle: int = 100
    github_created_days: int = 1
    github_max_pages_per_cycle: int = 3
    github_org_owners_only: bool = True
    github_token: str = ""
    github_api_url: str = "https://api.github.com"
    github_web_url: str = "https://github.com"
    seeds_ct_base_url: str = "https://issued.live/api/feed"
    seeds_ct_validate: bool = True
    seeds_validate: bool = True
    seeds_product_hunt_token: str = ""
    seeds_product_hunt_base_url: str = "https://api.producthunt.com/v2/api/graphql"
    seeds_product_hunt_max: int = 50
    seeds_product_hunt_order: str = "RANKING"
    seeds_job_board_slugs: list[str] = field(default_factory=list)
    seeds_job_board_max_per_cycle: int = 50
    seeds_formd_base_url: str = "https://efts.sec.gov/LATEST/search-index"
    seeds_formd_user_agent: str = ""
    seeds_formd_tlds: list[str] = field(default_factory=lambda: ["com", "io", "ai"])
    seeds_formd_max_per_cycle: int = 100
    seeds_commoncrawl_base_url: str = ""
    seeds_commoncrawl_tlds: list[str] = field(
        default_factory=lambda: ["io", "dev", "ai", "tech", "app", "co"]
    )
    seeds_cc_max_bytes: int = 2_000_000
    seeds_cc_max_lines: int = 5000

    # --- seeds ---
    seed_sources: tuple[str, ...] = ("project",)
    with_crtsh: bool = False
    with_commoncrawl: bool = False

    # --- cross-domain link seeding (additive, bounded, on by default) ---
    link_seeding: bool = True
    link_seed_max_per_page: int = 10
    link_seed_max_per_cycle: int = 200
    link_seed_denylist: list[str] = field(
        default_factory=lambda: [
            "google.com",
            "googleapis.com",
            "gstatic.com",
            "facebook.com",
            "twitter.com",
            "x.com",
            "linkedin.com",
            "github.com",
            "youtube.com",
            "cloudflare.com",
            "akamai.com",
            "akamaiedge.net",
            "amazonaws.com",
            "cloudfront.net",
            "schema.org",
            "w3.org",
            "wikipedia.org",
            "archive.org",
            "oc-test.com",
            "amplifyapp.com",
            "pages.dev",
            "vercel.app",
        ]
    )

    # --- intel modules + graph store (opt-in per run via CLI flags) ---
    use_graph: bool = True
    scope_intel_to_seeds: bool = (
        True  # drop intel deposits whose email domain is off-seed (noise guard)
    )
    reorganise_each_cycle: bool = (
        True  # junk-sweep + reclassify + prune after every cycle
    )
    graph_name: str = "graph.db"
    intel_github: bool = False
    clone_lane: bool = False
    clone_orgs: list[str] = field(default_factory=list)
    clone_max_repos: int = 12
    github_api_url: str = "https://api.github.com"
    github_web_url: str = "https://github.com"
    seeds_ct_base_url: str = "https://issued.live/api/feed"
    seeds_ct_validate: bool = True
    seeds_validate: bool = True
    seeds_product_hunt_token: str = ""
    seeds_product_hunt_base_url: str = "https://api.producthunt.com/v2/api/graphql"
    seeds_product_hunt_max: int = 50
    seeds_product_hunt_order: str = "RANKING"
    seeds_job_board_slugs: list[str] = field(default_factory=list)
    seeds_job_board_max_per_cycle: int = 50
    seeds_formd_base_url: str = "https://efts.sec.gov/LATEST/search-index"
    seeds_formd_user_agent: str = ""
    seeds_formd_tlds: list[str] = field(default_factory=lambda: ["com", "io", "ai"])
    seeds_formd_max_per_cycle: int = 100
    seeds_commoncrawl_base_url: str = ""
    seeds_commoncrawl_tlds: list[str] = field(
        default_factory=lambda: ["io", "dev", "ai", "tech", "app", "co"]
    )
    seeds_cc_max_bytes: int = 2_000_000
    seeds_cc_max_lines: int = 5000
    keep_clones: bool = False
    deep_lane: bool = True
    browser_lane: bool = True
    browser_provision: bool = (
        True  # verify the paired browser at daemon init and fetch it when missing
    )
    http_lane: bool = False
    deep_max_pages: int = 15  # per-domain page cap for the deep lane
    browser_workers: int = (
        3  # parallel Camoufox processes for browser/deep lanes (own device each)
    )
    browser_batch_pages: int = 20  # queued pages per browser quantum
    browser_max_batches: int = 25  # browser batches per cycle (lane fairness)
    browser_settle_ms: int = 4000  # settle budget per rendered page
    browser_scroll_steps: int = 6  # scroll-to-stable steps per rendered page
    block_webgl: bool = False  # skip the host GPU probe and block WebGL
    browser_drainer: bool = False  # daemon owns the queue in a drainer thread
    min_free_mb: int = 500  # disk guard: pause cycles below this free space
    proxy_endpoints: list[dict[str, str]] = field(default_factory=list)
    browser_profiles: list[dict[str, Any]] = field(default_factory=list)
    capture_on_failure: bool = False
    http_transport: str = "httpx"
    deepen_pass: bool = (
        True  # second, deeper HTTP pass over domains that yielded emails
    )
    deepen_max_pages: int = 80  # page cap for the deepen pass
    deepen_max_depth: int = (
        25  # link depth for the deepen pass (pass 1 uses max_depth=3)
    )
    intel_registries: bool = False
    intel_dns: bool = False
    dns_base_url: str = "https://dns.google/resolve"
    npm_base_url: str = "https://registry.npmjs.org"
    pypi_base_url: str = "https://pypi.org"
    hn_base_url: str = "https://hn.algolia.com/api/v1"
    intel_hn: bool = False
    intel_stage: bool = False
    intel_ats: bool = False
    intel_rerank: bool = False
    intel_archive: bool = False
    github_mode: str = "api"  # api | clone | both (clone = no API hammering)
    graph_expand_depth: int = 0  # 0 = deposit only, >0 = relationship walking
    graph_expand_cap: int = 40  # max new nodes per domain from expansion

    # --- extraction ---
    follow_priority_re: str = (
        r"(about|team|contact|career|legal|privacy|terms|manifesto|blog|"
        r"company|imprint|people|join|author|whitepaper|research)"
    )
    skip_path_prefixes: tuple[str, ...] = (
        "/cdn-cgi/",
        "/wp-admin/",
        "/wp-login",
        "/cart",
        "/checkout",
        "/login",
        "/signup",
        "/signin",
        "/sign-up",
        "/register",
        "/account",
        "/logout",
        "/search?",
        "/tag/",
        "/category/",
    )

    def out_path(self, name: str) -> Path:
        return self.out_dir / name

    def ensure_dirs(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)


# Localparts that mark a mailbox as a functional/generic inbox rather than
# a named person. Compared against the part before '@' (and before '+').
# Canonical list lives in generic_localparts.txt beside this file (single-file
# builds copy it next to the launcher script); the embedded core set below is the
# fallback so classification never silently degrades to "everything personal".
_GENERIC_CORE = frozenset(
    {
        "info",
        "contact",
        "hello",
        "hi",
        "hey",
        "team",
        "office",
        "support",
        "help",
        "sales",
        "marketing",
        "careers",
        "jobs",
        "job",
        "hiring",
        "recruiting",
        "talent",
        "hr",
        "admin",
        "noreply",
        "no-reply",
        "webmaster",
        "postmaster",
        "abuse",
        "security",
        "privacy",
        "legal",
        "press",
        "media",
        "pr",
        "inquiries",
        "enquiries",
        "general",
        "founders",
        "apply",
        "applications",
        "work",
        "join",
        "inbox",
    }
)


def _load_generic_localparts() -> frozenset[str]:
    entries = set(_GENERIC_CORE)
    here = Path(__file__).resolve().parent
    for cand in (
        here / "generic_localparts.txt",
        here.parent / "generic_localparts.txt",
        here.parent.parent / "generic_localparts.txt",
    ):
        if cand.exists():
            for line in cand.read_text(encoding="utf-8").splitlines():
                w = line.strip().lower()
                if w and not w.startswith("#"):
                    entries.add(w)
            break
    return frozenset(entries)


GENERIC_LOCALPARTS = _load_generic_localparts()


def _load_government_domains() -> frozenset[str]:
    entries: set[str] = set()
    here = Path(__file__).resolve().parent
    for cand in (
        here / "government_domains.txt",
        here.parent / "government_domains.txt",
        here.parent.parent / "government_domains.txt",
    ):
        if cand.exists():
            for line in cand.read_text(encoding="utf-8").splitlines():
                w = line.strip().lower().lstrip(".")
                if w and not w.startswith("#"):
                    entries.add(w)
            break
    return frozenset(entries)


# Canonical list lives in government_domains.txt beside this file.
GOVERNMENT_DOMAINS = _load_government_domains()

# Domains that appear in demo/placeholder content. Addresses at these are
# never filed as real leads.
PLACEHOLDER_DOMAINS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "example.edu",
        "acme.com",
        "acme.org",
        "acme.inc",
        "domain.com",
        "yourdomain.com",
        "company.com",
        "test.com",
        "localhost",
        "email.com",
    }
)

# Freemail domains: a personal address here can still be a real person's
# mailbox (founders use Gmail), so they are classified "personal_freemail"
# rather than third-party.
FREEMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "googlemail.com",
        "icloud.com",
        "me.com",
        "protonmail.com",
        "proton.me",
        "outlook.com",
        "hotmail.com",
        "yahoo.com",
        "aol.com",
    }
)


def load_config_from_env() -> CrawlConfig:
    """Build a config, letting a few env vars override for ops convenience."""
    cfg = CrawlConfig()
    if v := os.environ.get("CRAWLER_WORKERS"):
        with contextlib.suppress(ValueError):
            cfg.workers = max(1, int(v))
    if v := os.environ.get("CRAWLER_OUT_DIR"):
        cfg.out_dir = Path(v)
    if v := os.environ.get("CRAWLER_PROXY_URL"):
        cfg.proxy_url = v
    return cfg
