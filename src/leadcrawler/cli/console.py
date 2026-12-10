"""Operator console: subcommand CLI over the engine + discovery + registry.

    leadcrawler crawl    [--from-project] [--domains-file F] [--domain D...]
    leadcrawler discover [--sources yc,hn,hn-show,outbound,crtsh,gh-trending]
    leadcrawler registry
    leadcrawler stats    [--out-dir DIR]
    leadcrawler emails   [--kind KIND] [--limit N] [--random N] [--out-dir DIR]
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
    for name in ("results.jsonl", "deep_results.jsonl", "browser_results.jsonl", "browser_queue.jsonl"):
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
            if not domains:
                log.warning("collect_domains returned 0 domains (check INTERNSHIP_ROOT=%s); "
                            "scheduler scoping disabled this cycle", PROJECT_ROOT)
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
    print("Self-update: `leadcrawler update --check` (compare with GitHub),")
    print("  `leadcrawler update --restart` (download, swap, restart walker).")
    print("Full playbook: notes/how-to-update.md and notes/email-routes.md.")
    return 0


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
    """Remote HEAD sha with fallbacks: GitHub API first (rate-limited to
    60/hr unauthenticated — a shared VM IP hits 403 fast), then
    `git ls-remote` over the git protocol (no API quota)."""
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
    # Inherit the WALKER's environment, not the update shell's: the original
    # launch ran with INTERNSHIP_ROOT/PYTHONPATH set; losing them relaunches
    # a walker that finds zero project seeds (observed live 2026-12-10).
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
    # Graceful handlers finish the current page/lane step; a clone-lane
    # `git clone` subprocess alone can run to its 300s timeout (observed
    # live 2026-12-10: walker ignored the 90s grace inside a clone).
    # Wait up to ~6 min before declaring the restart failed.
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

    ps = sub.add_parser("stats", help="frontier/graph (incl. email kinds)/results/reorg status as JSON")
    ps.add_argument("--out-dir", default=None)
    ps.set_defaults(func=cmd_stats)

    pem = sub.add_parser("emails", help="list graph emails with kind + provenance source")
    pem.add_argument("--kind", default="all", help="personal|personal_freemail|generic|third_party|placeholder|unclassified|all")
    pem.add_argument("--limit", type=int, default=20)
    pem.add_argument("--random", type=int, default=0, help="sample N at random instead of first N")
    pem.add_argument("--out-dir", default=None)
    pem.set_defaults(func=cmd_emails)

    pe = sub.add_parser("explain", help="print usage docs")
    pe.set_defaults(func=cmd_explain)

    pst = sub.add_parser("stop", help="touch STOP in the output dir (graceful halt)")
    pst.add_argument("--out-dir", default=None)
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
