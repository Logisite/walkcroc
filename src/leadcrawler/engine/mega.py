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
from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

from ..core.config import CrawlConfig
from .engine import Crawler
from .scheduler import _reclassify, is_asset_url, is_junk_email

log = logging.getLogger(__name__)

import re as _re_mod

_EMAIL_RE = _re_mod.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_START_RE = _re_mod.compile(r"(about|team|contact|career|legal|privacy|terms|manifesto|blog|company|imprint|people|join|author)", _re_mod.I)
_SKIP_PREFIXES = ("/cdn-cgi/", "/wp-admin/", "/wp-login", "/cart", "/checkout", "/login", "/signup", "/register", "/account")
_BROWSER = None


def _cf_decode(hexstr):
    try:
        key = int(hexstr[:2], 16)
        return "".join(chr(key ^ int(hexstr[i:i + 2], 16)) for i in range(2, len(hexstr), 2))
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
        from ..intel import github as github_intel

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
