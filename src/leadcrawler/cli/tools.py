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
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[2]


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


