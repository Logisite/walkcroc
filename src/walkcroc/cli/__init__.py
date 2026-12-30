"""WalkCroc CLI: thin loopback API client plus the serve command."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from walkcroc.cli.client import Client, ClientError
from walkcroc.cli.doctor import cmd_doctor
from walkcroc.cli.export import cmd_export
from walkcroc.cli.fetch import cmd_fetch


def _default_state_dir() -> Path:
    return Path.home() / ".local" / "state" / "walkcroc"


def _default_out_dir() -> Path:
    return Path.home() / ".local" / "share" / "walkcroc"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="walkcroc")
    parser.add_argument("--state-dir", type=Path, default=_default_state_dir())
    sub = parser.add_subparsers(dest="command", required=True)
    serve_p = sub.add_parser("serve")
    serve_p.add_argument("--out-dir", type=Path, default=_default_out_dir())
    serve_p.add_argument("--host", default="127.0.0.1")
    serve_p.add_argument("--port", type=int, default=6799)
    serve_p.add_argument("--cycle-sleep", type=float, default=30.0)
    serve_p.add_argument("--seed", action="append", default=[])
    serve_p.add_argument(
        "--mode", choices=["auto", "cycle", "reconcile"], default="auto"
    )
    sub.add_parser("stats")
    emails_p = sub.add_parser("emails")
    emails_p.add_argument("domain", nargs="?", default="")
    emails_p.add_argument("--limit", type=int, default=100)
    neigh_p = sub.add_parser("neighbors")
    neigh_p.add_argument("label")
    neigh_p.add_argument("--kind", default="")
    neigh_p.add_argument("--hops", type=int, default=1)
    pagerank_p = sub.add_parser("pagerank")
    pagerank_p.add_argument("label")
    pagerank_p.add_argument("--kind", default="")
    pagerank_p.add_argument("--top", type=int, default=20)
    comm_p = sub.add_parser("communities")
    comm_p.add_argument("--limit", type=int, default=20)
    bridges_p = sub.add_parser("bridges")
    bridges_p.add_argument("--top", type=int, default=20)
    cores_p = sub.add_parser("cores")
    cores_p.add_argument("--limit", type=int, default=100)
    influence_p = sub.add_parser("influence")
    influence_p.add_argument("--top", type=int, default=20)
    cliques_p = sub.add_parser("cliques")
    cliques_p.add_argument("--k", type=int, default=3)
    cliques_p.add_argument("--limit", type=int, default=20)
    prov_p = sub.add_parser("provenance")
    prov_p.add_argument("target", help="domain or email address")
    sub.add_parser("reorg")
    path_p = sub.add_parser("path")
    path_p.add_argument("from_label")
    path_p.add_argument("to_label")
    path_p.add_argument("--from-kind", default="")
    path_p.add_argument("--to-kind", default="")
    tree_p = sub.add_parser("tree")
    tree_p.add_argument("domain")
    watch_p = sub.add_parser("watch")
    watch_p.add_argument("--interval", type=float, default=1.0)
    watch_p.add_argument("--once", action="store_true")
    run_p = sub.add_parser("run")
    run_p.add_argument("name", help="desired spec name or orchestrating run name")
    export_p = sub.add_parser("export")
    export_p.add_argument("--domain", default="")
    export_p.add_argument("--format", choices=["tsv", "jsonl"], default="tsv")
    export_p.add_argument("--out", type=Path, default=None)
    init_p = sub.add_parser("init")
    init_p.add_argument("--force", action="store_true")
    apply_p = sub.add_parser("apply")
    apply_p.add_argument("files", nargs="+")
    plan_p = sub.add_parser("plan")
    plan_p.add_argument("file", type=Path)
    sub.add_parser("status")
    sub.add_parser("doctor")
    fetch_p = sub.add_parser("fetch")
    fetch_p.add_argument("url")
    fetch_p.add_argument("--json", action="store_true")
    sub.add_parser("stop")
    start_p = sub.add_parser("start")
    start_p.add_argument("--out-dir", type=Path, default=_default_out_dir())
    start_p.add_argument("--port", type=int, default=6799)
    restart_p = sub.add_parser("restart")
    restart_p.add_argument("--out-dir", type=Path, default=_default_out_dir())
    restart_p.add_argument("--port", type=int, default=6799)
    return parser


def _print(payload: object) -> None:
    sys.stdout.write(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "serve":
        from walkcroc.daemon.serve import serve

        return serve(
            out_dir=args.out_dir,
            state_dir=args.state_dir,
            host=args.host,
            port=args.port,
            cycle_sleep=args.cycle_sleep,
            seeds=tuple(args.seed),
            mode=args.mode,
        )
    if args.command == "init":
        return _init_cmd(args.state_dir, args.force)
    if args.command == "apply":
        return _apply_cmd(args.state_dir, args.files)
    client = Client(args.state_dir)
    if args.command == "export":
        client.timeout = 30.0
    try:
        return _dispatch(client, args)
    except ClientError as e:
        sys.stderr.write(f"{e}\n")
        return 1


def _cmd_stats(client: Client, _args: argparse.Namespace) -> int:
    _print(client.stats())
    return 0


def _cmd_emails(client: Client, args: argparse.Namespace) -> int:
    _print(client.emails(args.domain, args.limit))
    return 0


def _cmd_tree(client: Client, args: argparse.Namespace) -> int:
    _print(client.tree(args.domain))
    return 0


def _cmd_stop(client: Client, _args: argparse.Namespace) -> int:
    try:
        _print(client.stop())
    except ClientError:
        return _stop_fallback(client.state_dir)
    return 0


def _cmd_start(client: Client, args: argparse.Namespace) -> int:
    from walkcroc.daemon import lifecycle

    if client.running():
        _print({"started": False, "reason": "already_running"})
        return 0
    lifecycle.start_service(client.state_dir, args.out_dir, args.port)
    _print({"started": True, "out_dir": str(args.out_dir), "port": args.port})
    return 0


def _cmd_restart(client: Client, args: argparse.Namespace) -> int:
    from walkcroc.daemon import lifecycle

    stopped = False
    if client.running():
        try:
            client.stop()
        except ClientError:
            _stop_fallback(client.state_dir)
        deadline = time.monotonic() + 120
        while client.running() and time.monotonic() < deadline:
            time.sleep(0.2)
        stopped = True
    lifecycle.start_service(client.state_dir, args.out_dir, args.port)
    _print({"restarted": True, "stopped": stopped, "port": args.port})
    return 0


def _cmd_status(client: Client, _args: argparse.Namespace) -> int:
    _print(client.status())
    return 0


def _cmd_plan(client: Client, args: argparse.Namespace) -> int:
    _print(client.plan(args.file.read_text(encoding="utf-8")))
    return 0


def _cmd_watch(client: Client, args: argparse.Namespace) -> int:
    return _watch(client, args.interval, args.once)


def _cmd_run(client: Client, args: argparse.Namespace) -> int:
    payload = client.watch()
    specs = payload.get("specs") or []
    by_name = {s.get("name"): s for s in specs if isinstance(s, dict)}
    target = by_name.get(args.name)
    if target is None:
        sys.stderr.write(f"unknown run: {args.name} (known: {sorted(by_name)})\n")
        return 1
    wanted = [args.name]
    orchestrates = list(target.get("orchestrates") or [])
    if orchestrates:
        wanted = [n for n in orchestrates if n in by_name]
    quanta = payload.get("quanta") or {}
    out_dir = Path(str(client.info.get("out_dir") or "")) if client.info else Path()

    def _size(name: str) -> int:
        path = out_dir / name
        return path.stat().st_size if path.exists() else 0

    _print(
        {
            "run": args.name,
            "orchestrates": orchestrates,
            "phase": payload.get("phase"),
            "specs": [by_name[n] for n in wanted],
            "quanta": {f"spec:{n}": quanta.get(f"spec:{n}", {}) for n in wanted},
            "today": payload.get("today"),
            "graph": payload.get("graph"),
            "frontier": payload.get("frontier"),
            "rerank": payload.get("rerank"),
            "fleet_alive": (payload.get("fleet") or {}).get("alive"),
            "browser_queue_len": payload.get("browser_queue_len"),
            "db_bytes": {
                "graph.db": _size("graph.db"),
                "frontier.db": _size("frontier.db"),
            },
        }
    )
    return 0


def _dispatch(client: Client, args: argparse.Namespace) -> int:
    handler = _HANDLERS.get(args.command)
    if handler is None:
        return 0
    return handler(client, args)


def _cmd_provenance(client: Client, args: argparse.Namespace) -> int:
    target = args.target
    if "@" in target:
        _print(client.provenance(email=target))
    else:
        _print(client.provenance(domain=target))
    return 0


def _cmd_reorg(client: Client, args: argparse.Namespace) -> int:
    _print(client.reorganise())
    return 0


def _dispatch_graph(client: Client, args: argparse.Namespace) -> int:
    """Graph-analysis verbs (neighbors/pagerank/communities/path)."""
    if args.command == "neighbors":
        _print(client.neighbors(args.label, args.kind or None, args.hops))
    elif args.command == "pagerank":
        _print(client.pagerank(args.label, args.kind or None, args.top))
    elif args.command == "communities":
        _print(client.communities(args.limit))
    elif args.command == "bridges":
        _print(client.bridges(args.top))
    elif args.command == "cores":
        _print(client.cores(args.limit))
    elif args.command == "influence":
        _print(client.influence(args.top))
    elif args.command == "cliques":
        _print(client.cliques(args.k, args.limit))
    elif args.command == "path":
        _print(
            client.graph_path(
                args.from_label,
                args.to_label,
                args.from_kind or None,
                args.to_kind or None,
            )
        )
    return 0


_HANDLERS: dict[str, Callable[[Client, argparse.Namespace], int]] = {
    "stats": _cmd_stats,
    "emails": _cmd_emails,
    "tree": _cmd_tree,
    "export": cmd_export,
    "stop": _cmd_stop,
    "start": _cmd_start,
    "restart": _cmd_restart,
    "status": _cmd_status,
    "doctor": cmd_doctor,
    "fetch": cmd_fetch,
    "plan": _cmd_plan,
    "watch": _cmd_watch,
    "run": _cmd_run,
    "neighbors": _dispatch_graph,
    "pagerank": _dispatch_graph,
    "communities": _dispatch_graph,
    "bridges": _dispatch_graph,
    "cores": _dispatch_graph,
    "influence": _dispatch_graph,
    "cliques": _dispatch_graph,
    "path": _dispatch_graph,
    "provenance": _cmd_provenance,
    "reorg": _cmd_reorg,
}


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)


def _init_cmd(state_dir: Path, force: bool) -> int:
    from walkcroc.daemon.specs import DEFAULT_CONFIG, SAMPLE_SPEC

    desired = state_dir / "desired"
    desired.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    for path, text in [
        (state_dir / "config.toml", DEFAULT_CONFIG),
        (desired / "example-hunt.toml", SAMPLE_SPEC),
    ]:
        if path.exists() and not force:
            continue
        _atomic_write(path, text)
        created.append(str(path))
    _print({"state_dir": str(state_dir), "desired": str(desired), "created": created})
    return 0


def _apply_cmd(state_dir: Path, files: list[str]) -> int:
    from walkcroc.daemon.specs import parse_spec_text

    desired = state_dir / "desired"
    desired.mkdir(parents=True, exist_ok=True)
    staged: list[tuple[Path, str]] = []
    for name in files:
        path = Path(name)
        text = path.read_text(encoding="utf-8")
        _spec, errors = parse_spec_text(text, source=path.name)
        if errors:
            sys.stderr.write(f"{path.name}: {'; '.join(errors)}\n")
            return 1
        staged.append((desired / f"{path.stem}.toml", text))
    for dest, text in staged:
        _atomic_write(dest, text)
    _print({"applied": [str(d) for d, _t in staged]})
    return 0


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _stop_fallback(state_dir: Path, grace: float = 5.0) -> int:
    from walkcroc.daemon import lifecycle

    info = lifecycle.read_service_info(state_dir)
    pid = info.get("pid") if info else None
    if not isinstance(pid, int):
        sys.stderr.write("daemon not running (no live service registry entry)\n")
        return 1
    if not _alive(pid):
        _print({"stopped_pid": pid, "signal": "already_dead"})
        return 0
    signalled = "SIGTERM"
    with suppress(ProcessLookupError):
        os.kill(pid, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    if _alive(pid):
        with suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
        signalled = "SIGKILL"
    _print({"stopped_pid": pid, "signal": signalled})
    return 0


def _watch(client: Client, interval: float, once: bool) -> int:
    try:
        while True:
            payload = client.watch()
            today = payload.pop("today", None)
            ordered = {"today": today, **payload} if today is not None else payload
            sys.stdout.write(json.dumps(ordered, default=str) + "\n")
            sys.stdout.flush()
            if once:
                return 0
            time.sleep(max(0.05, interval))
    except KeyboardInterrupt:
        return 0
    except ClientError as e:
        sys.stderr.write(f"{e}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
