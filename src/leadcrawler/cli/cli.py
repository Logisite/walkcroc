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
from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from pathlib import Path

from ..core.config import CrawlConfig, PROJECT_ROOT, load_config_from_env
from ..engine.engine import Crawler
from ..intel import seeds as seedlib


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


if __name__ == "leadcrawler.cli.cli":
    pass  # engine CLI imported by console; direct `python -m leadcrawler.cli.cli` still works via __main__ below
elif __name__ == "__main__":
    raise SystemExit(main())
