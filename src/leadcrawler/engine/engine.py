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
from __future__ import annotations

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

from ..core.config import CrawlConfig
from ..parse.extract import extract_from_html
from ..fetch.fetcher import Fetcher
from ..store.frontier import Frontier
from ..store.graphdb import GraphDB
from ..fetch.robots import RobotsCache
from ..fetch.sitemap import discover_sitemap_urls
from ..intel import archive as archive_intel
from ..intel import dns as dns_intel
from ..intel import github as github_intel
from ..intel import hn as hn_intel
from ..intel import registries as registry_intel
from ..intel import graphwalk
from ..intel import seeds as seedlib
from .scheduler import is_asset_url, is_junk_email, prioritise, reorganise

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
