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
from .scheduler import _reclassify, is_junk_email

log = logging.getLogger(__name__)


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

        import re as _re
        email_re = _re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

        def cf_decode(hexstr):
            try:
                b = bytes.fromhex(hexstr)
                return "".join(chr(x ^ b[0]) for x in b[1:])
            except Exception:
                return ""

        targets = []
        for line in lines[:max_pages]:
            try:
                targets.append(json.loads(line))
            except Exception:
                continue
        remaining = lines[max_pages:]
        with Camoufox(headless=True, humanize=True, os="linux", locale="en-US") as browser:
            with open(self._browser_results, "a", encoding="utf-8") as fh:
                for t in targets:
                    if self.stop_event.is_set():
                        remaining.insert(0, json.dumps(t))
                        continue
                    url = t.get("url", "")
                    ctx = browser.new_context()
                    rec = {"domain": t.get("domain", ""), "url": url, "reason": t.get("reason", "")}
                    try:
                        page = ctx.new_page()
                        page.set_default_timeout(20_000)  # bounds evaluate/title hangs, not just goto
                        resp = page.goto(url, wait_until="domcontentloaded", timeout=45_000)
                        page.wait_for_timeout(1800)
                        body = page.inner_text("body")[:25000]
                        emails = set(email_re.findall(body))
                        try:
                            for m in page.evaluate("() => Array.from(document.querySelectorAll('a[href^=\"mailto:\"]')).map(a => a.getAttribute('href'))") or []:
                                emails.update(email_re.findall(m))
                        except Exception:
                            pass
                        try:
                            for h in page.evaluate("() => Array.from(document.querySelectorAll('[data-cfemail]')).map(e => e.getAttribute('data-cfemail'))") or []:
                                d = cf_decode(h)
                                if "@" in d:
                                    emails.add(d)
                        except Exception:
                            pass
                        rec.update({"status": resp.status if resp else None, "title": page.title(),
                                    "emails": sorted(emails), "ts": time.time()})
                        stats["rendered"] += 1
                        stats["emails"] += len(emails)
                        if self.engine.graph is not None:
                            for em in emails:
                                if is_junk_email(em):
                                    continue
                                if _reclassify(em, self.engine.seed_domains or set()) in ("generic", "placeholder"):
                                    continue  # generic boxes are not graphed (raw list stays in browser_results)
                                try:
                                    self.engine.graph.add_edge("page", page.url, "found_on", "email", em, page.url)
                                except Exception:
                                    pass
                    except Exception as e:  # noqa: BLE001 - record, next page (supervisor rule)
                        rec["error"] = str(e)[:240]
                        stats["errors"] += 1
                        log.warning("browser lane failed %s: %s", url, e)
                    finally:
                        ctx.close()
                    fh.write(json.dumps(rec) + "\n")
                    fh.flush()
        # rewrite queue with what remains (processed ones are in results)
        queue_path.write_text("\n".join(remaining) + ("\n" if remaining else ""), encoding="utf-8")
        log.info("browser lane: rendered=%d emails=%d errors=%d remaining=%d",
                 stats["rendered"], stats["emails"], stats["errors"], len(remaining))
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
        """Browser-rendered BFS per domain — the former deep_crawler lane,
        now depositing into the shared graph/frontier (never /tmp:
        clones/state live under the output dir)."""
        stats = {"domains": 0, "pages": 0, "emails": 0, "errors": 0}
        if not self._browser_lane_available():
            log.info("deep lane unavailable (camoufox missing); skipping %d domains", len(domains))
            return stats
        from camoufox.sync_api import Camoufox

        import re as _re
        email_re = _re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
        start_re = _re.compile(r"(about|team|contact|career|legal|privacy|terms|manifesto|blog|company|imprint|people|join|author)", _re.I)
        skip_prefixes = ("/cdn-cgi/", "/wp-admin/", "/wp-login", "/cart", "/checkout", "/login", "/signup", "/register", "/account")

        def cf_dec(hexstr):
            try:
                b = bytes.fromhex(hexstr)
                return "".join(chr(x ^ b[0]) for x in b[1:])
            except Exception:
                return ""

        results_path = self.cfg.out_path("deep_results.jsonl")
        with Camoufox(headless=True, humanize=True, os="linux", locale="en-US") as browser:
            with open(results_path, "a", encoding="utf-8") as fh:
                for domain in domains:
                    if self.stop_event.is_set():
                        break
                    stats["domains"] += 1
                    dstart = time.time()
                    ctx = browser.new_context()
                    seen: set[str] = set()
                    queue = [f"https://{domain}/"]
                    pages = 0
                    try:
                        while queue and pages < max_pages and (time.time() - dstart) < budget_seconds:
                            if self.stop_event.is_set():
                                break
                            url = queue.pop(0)
                            from urllib.parse import urlparse as _up
                            path = _up(url).path or "/"
                            host = (_up(url).hostname or "").lower()
                            if url in seen or any(path.startswith(p) for p in skip_prefixes):
                                continue
                            if not (host == domain or host.endswith("." + domain)):
                                continue
                            seen.add(url)
                            page = ctx.new_page()
                            page.set_default_timeout(20_000)
                            rec = {"domain": domain, "url": url, "ts": time.time()}
                            try:
                                resp = page.goto(url, wait_until="domcontentloaded", timeout=30_000)
                                page.wait_for_timeout(1200)
                                body = page.inner_text("body")[:30000]
                                emails = set(email_re.findall(body))
                                try:
                                    for m in page.evaluate("() => Array.from(document.querySelectorAll('a[href^=\"mailto:\"]')).map(a => a.getAttribute('href'))") or []:
                                        emails.update(email_re.findall(m))
                                except Exception:
                                    pass
                                try:
                                    for h in page.evaluate("() => Array.from(document.querySelectorAll('[data-cfemail]')).map(e => e.getAttribute('data-cfemail'))") or []:
                                        dd = cf_dec(h)
                                        if "@" in dd:
                                            emails.add(dd)
                                except Exception:
                                    pass
                                rec.update({"status": resp.status if resp else None, "title": page.title(),
                                            "emails": sorted(emails), "ts": time.time()})
                                stats["emails"] += len(emails)
                                if self.engine.graph is not None:
                                    for em in emails:
                                        if is_junk_email(em):
                                            continue
                                        if _reclassify(em, self.engine.seed_domains or set()) in ("generic", "placeholder"):
                                            continue  # generic boxes are not graphed (raw list stays in deep_results)
                                        try:
                                            self.engine.graph.add_edge("page", page.url, "found_on", "email", em, page.url)
                                        except Exception:
                                            pass
                                try:
                                    links = page.evaluate("() => Array.from(document.querySelectorAll('a[href]')).map(a => a.href)") or []
                                except Exception:
                                    links = []
                                cands = []
                                for href in links:
                                    hh = (_up(href).hostname or "").lower()
                                    pp = _up(href).path or "/"
                                    if (hh == domain or hh.endswith("." + domain)) and href not in seen:
                                        cands.append((0 if start_re.search(pp) else 1, href))
                                cands.sort(key=lambda x: x[0])
                                for _, href in cands[:20]:
                                    if href not in queue:
                                        queue.append(href)
                            except Exception as e:  # noqa: BLE001 - supervisor rule
                                rec["error"] = str(e)[:200]
                                stats["errors"] += 1
                                log.warning("deep lane %s failed: %s", url, e)
                            finally:
                                page.close()
                            fh.write(json.dumps(rec) + "\n")
                            fh.flush()
                            try:
                                import os as _os
                                _os.fsync(fh.fileno())
                            except Exception:
                                pass
                            pages += 1
                            stats["pages"] += 1
                    finally:
                        ctx.close()
        return stats

    # -- one orchestration cycle -------------------------------------------
    def run_cycle(self, domains: list[str], clone_orgs: list[str] | None = None,
                  deep_domains: list[str] | None = None) -> dict:
        summaries = self.engine.crawl_domains(domains)
        stats = {"domains": len(summaries),
                 "pages": sum(s.pages for s in summaries),
                 "emails": sum(len(s.emails) for s in summaries)}
        # Deepen pass: domains that yielded emails are proven fertile, so
        # re-walk them deeper (more pages, depth+1) to reach author/team
        # branches pass 1's caps cut off. Zero-yield domains stay cheap.
        # (HTTP lane only; the browser lane still re-walks everything.)
        if getattr(self.cfg, "deepen_pass", False):
            yielding = [s.domain for s in summaries if s.emails and not s.skipped_done]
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
        if self._browser_lane_available():
            # drain cap raised from 20: HTTP queues js_empty/failed pages
            # faster than 20/cycle, so the old cap grew the backlog forever
            bstats = self.drain_browser_lane(max_pages=150)
            stats["browser"] = bstats
            stats["emails"] += bstats.get("emails", 0)
        else:
            stats["browser"] = {"queued_only": True}
        if self.cfg.clone_lane and clone_orgs:
            try:
                cstats = self._clone_lane(clone_orgs)
                stats["clone_lane"] = cstats
                stats["emails"] += cstats.get("commit_emails", 0) + cstats.get("header_emails", 0)
            except Exception as e:  # noqa: BLE001 - supervisor rule: lane dies, crawler lives
                log.warning("clone lane failed: %s", e)
                stats["clone_lane"] = {"error": str(e)[:200]}
        if deep_domains:
            # Deep lane re-walks EVERY pending domain by design (user
            # direction): HTTP finding some emails does not mean the
            # browser won't find more (JS-rendered team/contact pages).
            # Every browser-found email deposits into the shared graph
            # (page -> found_on -> email) in drain/deep lanes below.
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
        # checkpoint state.json after browser/clone/deep lanes too (was
        # only refreshed during the HTTP phase, so it lagged a full cycle)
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
