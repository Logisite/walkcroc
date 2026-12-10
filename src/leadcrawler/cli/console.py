"""Operator console entry point: main() dispatch + subcommand registry."""
from __future__ import annotations

import argparse
import sys

from .ops import cmd_stop, cmd_update
from .run import cmd_crawl, cmd_mega
from .stats import cmd_emails, cmd_stats, cmd_tree
from .tools import cmd_discover, cmd_explain, cmd_registry
from .watch import cmd_watch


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
