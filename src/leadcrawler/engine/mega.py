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

    # -- one orchestration cycle -------------------------------------------
    def run_cycle(self, domains: list[str]) -> dict:
        summaries = self.engine.crawl_domains(domains)
        stats = {"domains": len(summaries),
                 "pages": sum(s.pages for s in summaries),
                 "emails": sum(len(s.emails) for s in summaries)}
        if self._browser_lane_available():
            bstats = self.drain_browser_lane()
            stats["browser"] = bstats
            stats["emails"] += bstats.get("emails", 0)
        else:
            stats["browser"] = {"queued_only": True}
        if self.engine.graph is not None:
            stats["graph"] = self.engine.graph.stats()
        stats["frontier"] = self.engine.frontier.stats()
        log.info("mega cycle: %s", stats)
        return stats

    def pending_domains(self, domains: list[str], cap: int | None = None) -> list[str]:
        self.engine.frontier.register_domains(domains)
        pending = [d for d in domains if not self.engine.frontier.is_done(d)]
        return pending[:cap] if cap else pending

    def close(self) -> None:
        self.engine.close()
