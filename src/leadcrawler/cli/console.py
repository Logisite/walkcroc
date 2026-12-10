"""Operator console: subcommand CLI over the engine + discovery + registry.

    leadcrawler crawl    [--from-project] [--domains-file F] [--domain D...]
    leadcrawler discover [--sources yc,hn,hn-show,outbound,crtsh,gh-trending]
    leadcrawler registry
    leadcrawler stats    [--out-dir DIR]
    leadcrawler explain
    leadcrawler stop     [--out-dir DIR]

`crawl` forwards every flag to the engine CLI parser (see `--help` via
`leadcrawler crawl --help` after the subcommand). `discover` and
`registry` shell into the sibling scripts in tools/crawler/ so the
package stays self-contained. Exit codes: 0 ok, 130 stopped-by-signal,
2 usage/config error.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

from ..core.config import PROJECT_ROOT

TOOLS_DIR = Path(__file__).resolve().parents[2]  # tools/crawler/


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
            stats["graph"] = {
                "nodes_by_kind": dict(c.execute("SELECT kind,COUNT(*) FROM nodes GROUP BY kind").fetchall()),
                "edges": c.execute("SELECT COUNT(*) FROM edges").fetchone()[0],
            }
        except Exception as e:  # noqa: BLE001
            stats["graph_error"] = str(e)[:160]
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
    from ..core.config import load_config_from_env
    from ..engine.mega import MegaCrawler
    from .cli import apply_args, build_parser as engine_parser, collect_domains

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
            # scheduler seed scope = the FULL seed list (not this cycle's
            # capped batch), so on-target intel for any seed company is
            # kept and only true off-seed expansion noise is pruned.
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


def cmd_stats(args) -> int:
    print(json.dumps(_read_stats(Path(args.out_dir) if args.out_dir else _default_out_dir()), indent=2))
    return 0


def cmd_stop(args) -> int:
    out_dir = Path(args.out_dir) if args.out_dir else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    stop = out_dir / "STOP"
    stop.touch()
    print(f"stop requested: {stop} (walker exits after current page)")
    return 0


def cmd_explain(args) -> int:
    print(__doc__)
    print("Engine detail: `leadcrawler crawl --help`. Discovery/registry detail:")
    print("  python3 tools/crawler/discover_domains.py --help")
    print("  python3 tools/crawler/make_registry.py")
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


def cmd_crawl(args) -> int:
    from .cli import main as engine_main

    # Everything after `crawl` belongs to the engine parser. REMAINDER can
    # also capture `--` itself; drop a leading separator if present.
    rest = list(args.crawl_args or [])
    if rest and rest[0] == "--":
        rest = rest[1:]
    return int(engine_main(rest))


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

    ps = sub.add_parser("stats", help="frontier/graph/results/discovery status as JSON")
    ps.add_argument("--out-dir", default=None)
    ps.set_defaults(func=cmd_stats)

    pe = sub.add_parser("explain", help="print usage docs")
    pe.set_defaults(func=cmd_explain)

    pst = sub.add_parser("stop", help="touch STOP in the output dir (graceful halt)")
    pst.add_argument("--out-dir", default=None)
    pst.set_defaults(func=cmd_stop)
    return p


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # `crawl` forwards everything after the subcommand verbatim to the
    # engine parser (its flags include --domain, --workers, ...).
    if argv and argv[0] == "crawl":
        from .cli import main as engine_main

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
    raise SystemExit(main())
