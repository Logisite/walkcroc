"""Daemon app: loopback API plus serve lifecycle (lock, token, cycles)."""

from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time
import traceback
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

from walkcroc.bootstrap import checkpoint, run_cycle
from walkcroc.daemon import lifecycle, policy
from walkcroc.daemon.browser_fleet import BrowserFleet
from walkcroc.daemon.specs import SpecRegistry, desired_mode, parse_spec_text
from walkcroc.daemon.supervisor import ConfigWatcher, Supervisor
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graphdb import GraphDB
from walkcroc.kernel.migrate import migrate as schema_migrate

VERSION = "1.0.0"


@dataclass
class DaemonState:
    out_dir: Path
    state_dir: Path
    host: str
    port: int
    token: str
    stop: threading.Event
    started_at: float
    frontier: Frontier | None = None
    graph: GraphDB | None = None
    fleet: BrowserFleet | None = None
    phase: str = "starting"
    config_version: int = 0
    restart_required: list[str] = field(default_factory=list)
    mode: str = "cycle"
    specs_registry: SpecRegistry | None = None

    def close_handles(self) -> None:
        if self.frontier is not None:
            self.frontier.close()
            self.frontier = None
        if self.graph is not None:
            self.graph.close()
            self.graph = None


def _default_out_dir() -> Path:
    return Path.home() / ".local" / "share" / "walkcroc"


def _default_state_dir() -> Path:
    return Path.home() / ".local" / "state" / "walkcroc"


def _event_log(state_dir: Path) -> Path:
    return state_dir / "logs" / "walkcroc.jsonl"


def _recent_failures(out_dir: Path, limit: int = 20) -> list[dict[str, Any]]:
    path = out_dir / "failures.jsonl"
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]
    out: list[dict[str, Any]] = []
    for line in lines:
        with suppress(Exception):
            loaded: object = json.loads(line)
            if isinstance(loaded, dict):
                out.append(cast(dict[str, Any], loaded))
    return out


def _snapshot(state: DaemonState) -> dict[str, Any]:
    frontier = state.frontier or Frontier(state.out_dir / "frontier.db")
    graph = state.graph or GraphDB(state.out_dir / "graph.db")
    snap_state: dict[str, Any] = {}
    state_path = state.out_dir / "state.json"
    if state_path.exists():
        with suppress(Exception):
            loaded: object = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                snap_state = cast(dict[str, Any], loaded)
    queue_path = state.out_dir / "browser_queue.jsonl"
    queued = (
        len(queue_path.read_text(errors="ignore").splitlines())
        if queue_path.exists()
        else 0
    )
    spec_summaries = _spec_summaries(state, snap_state)
    heartbeat_age = None
    heartbeat_path = state.out_dir / "heartbeat"
    if heartbeat_path.exists():
        heartbeat_age = round(time.time() - heartbeat_path.stat().st_mtime, 3)
    return {
        "phase": state.phase,
        "service": "walkcroc",
        "mode": state.mode,
        "specs": spec_summaries,
        "quanta": snap_state.get("metrics", {}),
        "heartbeat_age_s": heartbeat_age,
        "last_checkpoint": snap_state.get("updated_at"),
        "config_version": state.config_version,
        "restart_required": state.restart_required,
        "fleet": state.fleet.stats() if state.fleet is not None else None,
        "frontier": frontier.stats(),
        "graph": graph.stats(),
        "state": snap_state,
        "browser_queue_len": queued,
        "recent_failures": _recent_failures(state.out_dir),
    }


def _spec_summaries(
    state: DaemonState, snap_state: dict[str, Any]
) -> list[dict[str, Any]]:
    if state.specs_registry is None:
        return []
    metrics = cast(dict[str, Any], snap_state.get("metrics") or {})
    out: list[dict[str, Any]] = []
    for spec in state.specs_registry.snapshot():
        entry = spec.to_dict()
        entry.update(metrics.get(f"spec:{spec.name}", {}))
        out.append(entry)
    return out


def _make_handler(state: DaemonState) -> type[BaseHTTPRequestHandler]:
    semaphore = threading.Semaphore(16)

    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, format: str, *args: Any) -> None:
            del format, args

        def _send(self, payload: dict[str, Any], status: int = 200) -> None:
            body = json.dumps(payload, default=str).encode()
            self.send_response(status)
            self.send_header("X-Request-Id", getattr(self, "_request_id", ""))
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authorized(self) -> bool:
            expected = lifecycle.read_token(state.state_dir) or ""
            reason = policy.authorize(
                self.headers.get("Authorization"),
                self.headers.get("Host", ""),
                expected,
                state.port,
            )
            if reason is not None:
                lifecycle.append_event(
                    _event_log(state.state_dir),
                    "auth.failed",
                    {"reason": reason, "path": self.path},
                )
                self._send({"error": reason}, 403 if reason == "bad_host" else 401)
                return False
            return True

        def do_GET(self) -> None:
            self._request_id = uuid.uuid4().hex
            if not semaphore.acquire(blocking=False):
                self._send({"error": "saturated"}, 503)
                return
            try:
                try:
                    self._dispatch_get()
                except Exception as e:
                    lifecycle.append_event(
                        _event_log(state.state_dir),
                        "daemon.handler_error",
                        {"detail": f"{type(e).__name__}: {e}"[:300]},
                    )
                    self._send({"error": "internal"}, 500)
            finally:
                semaphore.release()

        def _dispatch_get(self) -> None:
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            if parsed.path == "/api/health":
                self._send(
                    {
                        "status": "ok",
                        "service": "walkcroc",
                        "phase": state.phase,
                        "config_version": state.config_version,
                        "restart_required": state.restart_required,
                        "version": VERSION,
                        "pid": os.getpid(),
                        "uptime": round(time.time() - state.started_at, 3),
                    }
                )
                return
            if not self._authorized():
                return
            if parsed.path == "/api/status":
                self._send(
                    {
                        "mode": state.mode,
                        "config_version": state.config_version,
                        "restart_required": state.restart_required,
                        "specs": _spec_summaries(state, _snapshot(state)),
                    }
                )
            elif parsed.path == "/api/ready":
                db_ok = state.frontier.probe_write() if state.frontier else False
                fleet = state.fleet
                fleet_ok = fleet is None or (
                    fleet.stats()["alive"] >= 1 and not fleet.stats()["unavailable"]
                )
                ready = db_ok and fleet_ok and state.phase == "running"
                self._send(
                    {
                        "ready": ready,
                        "checks": {"db": db_ok, "fleet": fleet_ok},
                        "phase": state.phase,
                    },
                    200 if ready else 503,
                )
            elif parsed.path == "/api/stats":
                snap = _snapshot(state)
                self._send({"frontier": snap["frontier"], "graph": snap["graph"]})
            elif parsed.path == "/api/emails":
                self._emails(query)
            elif parsed.path == "/api/tree":
                self._tree(query)
            elif parsed.path == "/api/watch":
                self._send(_snapshot(state))
            else:
                self._send({"error": "not_found"}, 404)

        def do_POST(self) -> None:
            self._request_id = uuid.uuid4().hex
            if not semaphore.acquire(blocking=False):
                self._send({"error": "saturated"}, 503)
                return
            try:
                try:
                    self._dispatch_post()
                except Exception as e:
                    lifecycle.append_event(
                        _event_log(state.state_dir),
                        "daemon.handler_error",
                        {"detail": f"{type(e).__name__}: {e}"[:300]},
                    )
                    self._send({"error": "internal"}, 500)
            finally:
                semaphore.release()

        def _dispatch_post(self) -> None:
            if urlparse(self.path).path == "/api/plan":
                self._plan()
                return
            if urlparse(self.path).path != "/api/stop":
                self._send({"error": "not_found"}, 404)
                return
            if not self._authorized():
                return
            if state.phase in ("draining", "stopping", "stopped"):
                self._send({"stopping": True, "phase": state.phase})
                return
            state.phase = "draining"
            state.stop.set()
            self._send({"stopping": True, "phase": state.phase})

        def _plan(self) -> None:
            if not self._authorized():
                return
            length_raw = self.headers.get("Content-Length") or "0"
            length = int(length_raw) if length_raw.isdigit() else 0
            if length > 1_000_000:
                self._send({"valid": False, "errors": ["spec too large"]}, 400)
                return
            try:
                payload: object = json.loads(self.rfile.read(length) or b"{}")
            except Exception:
                self._send({"valid": False, "errors": ["invalid JSON body"]}, 400)
                return
            text = ""
            if isinstance(payload, dict):
                raw_text = cast(dict[str, Any], payload).get("spec")
                text = raw_text if isinstance(raw_text, str) else ""
            spec, errors = parse_spec_text(text, source="plan")
            if spec is None:
                self._send({"valid": False, "errors": errors}, 400)
                return
            frontier = state.frontier
            targets: list[dict[str, Any]] = []
            for domain in spec.domains:
                status = frontier.domain_status(domain) if frontier else None
                targets.append({"domain": domain, "status": status})
            selector_counts: dict[str, int] = {}
            if frontier is not None:
                for selector in spec.selectors:
                    if selector == "yielding":
                        selector_counts[selector] = len(
                            frontier.yielding_domains(limit=100_000)
                        )
                    elif selector == "browser_queue":
                        selector_counts[selector] = len(frontier.read_browser_queue())
                    else:
                        selector_counts[selector] = sum(
                            1
                            for d in frontier.pending_domains(limit=100_000)
                            if frontier.domain_status(d) == selector
                        )
            batch = int(spec.caps.get("browser_batch_pages") or 20)
            queue_len = len(frontier.read_browser_queue()) if frontier else 0
            projected = len(targets) + (queue_len + batch - 1) // max(1, batch)
            self._send(
                {
                    "valid": True,
                    "name": spec.name,
                    "kind": spec.kind,
                    "targets": targets,
                    "selectors": selector_counts,
                    "projected_quanta": projected,
                }
            )

        def _emails(self, query: dict[str, list[str]]) -> None:
            domain = (query.get("domain") or [""])[0]
            limit_raw = (query.get("limit") or ["100"])[0]
            limit = min(1000, int(limit_raw)) if limit_raw.isdigit() else 100
            offset_raw = (query.get("offset") or ["0"])[0]
            offset = int(offset_raw) if offset_raw.isdigit() else 0
            graph = state.graph or GraphDB(state.out_dir / "graph.db")
            if domain:
                prov = {
                    str(row["email"]): row["found_on"] for row in graph.export_emails()
                }
                base = graph.emails_for_domain(domain)
                rows: list[dict[str, Any]] = [
                    {**r, "found_on": prov.get(str(r.get("email", "")), [])}
                    for r in base
                ]
            else:
                rows = graph.export_emails()
            self._send(
                {
                    "domain": domain,
                    "total": len(rows),
                    "emails": rows[offset : offset + limit],
                }
            )

        def _tree(self, query: dict[str, list[str]]) -> None:
            domain = (query.get("domain") or [""])[0]
            frontier = state.frontier or Frontier(state.out_dir / "frontier.db")
            queued = frontier.queued_urls(domain) if domain else []
            status = frontier.domain_status(domain) if domain else None
            self._send(
                {
                    "domain": domain,
                    "status": status,
                    "total_queued": len(queued),
                    "queued": [
                        {"url": url, "priority": pri, "depth": depth}
                        for pri, url, depth in queued[:500]
                    ],
                }
            )

    return Handler


class DaemonHTTPServer(ThreadingHTTPServer):
    daemon_state: DaemonState


def create_server(
    out_dir: Path,
    state_dir: Path,
    host: str,
    port: int,
    token: str,
    stop: threading.Event,
    fleet: BrowserFleet | None = None,
    mode: str = "cycle",
    specs_registry: SpecRegistry | None = None,
) -> DaemonHTTPServer:
    out = Path(out_dir)
    state = DaemonState(
        out_dir=out,
        state_dir=Path(state_dir),
        host=host,
        port=port,
        token=token,
        stop=stop,
        started_at=time.time(),
        frontier=Frontier(out / "frontier.db"),
        graph=GraphDB(out / "graph.db"),
        fleet=fleet,
        phase="running",
        mode=mode,
        specs_registry=specs_registry,
    )
    httpd = DaemonHTTPServer((host, port), _make_handler(state))
    state.port = int(httpd.server_address[1])
    httpd.daemon_state = state
    return httpd


def _fail(state_dir: Path, reason: str, detail: str, tb: str = "") -> int:
    lifecycle.append_event(
        _event_log(state_dir),
        "daemon.start_failed",
        {
            "reason": reason,
            "detail": detail[:300],
            "traceback_tail": tb[-1200:] if tb else "",
        },
    )
    with suppress(Exception):
        sys.stderr.write(f"daemon start failed ({reason}): {detail[:300]}\n")
    return 2


def _run_migrations(out: Path, state_path: Path) -> int | None:
    try:
        report = schema_migrate(out)
    except Exception as e:
        return _fail(
            state_path,
            "migration_failed",
            f"{type(e).__name__}: {e}",
            traceback.format_exc(limit=8),
        )
    if report["migrated"]:
        lifecycle.append_event(_event_log(state_path), "daemon.migrated", report)
    return None


def _final_checkpoint(out: Path, cfg: CrawlConfig) -> None:
    with suppress(Exception):
        frontier = Frontier(out / "frontier.db")
        graph = GraphDB(out / "graph.db")
        try:
            from walkcroc.kernel.context import SliceContext

            checkpoint(
                SliceContext(
                    graph=graph, frontier=frontier, seeds=set(), config=cfg, out_dir=out
                )
            )
        finally:
            frontier.close()
            graph.close()


def _start_fleet(
    cfg: CrawlConfig, state_path: Path, supervisor: Supervisor
) -> BrowserFleet | None:
    if not cfg.browser_lane:
        return None
    fleet = BrowserFleet(cfg.browser_workers, event_log=_event_log(state_path))
    fleet.start()
    supervisor.on_shutdown(fleet.shutdown)
    return fleet


def _install_signal_handlers(stop: threading.Event) -> None:
    hits = [0]

    def _handler(signum: int, frame: object) -> None:
        del signum, frame
        hits[0] += 1
        if hits[0] >= 2:
            os._exit(3)
        stop.set()

    with suppress(ValueError):
        signal.signal(signal.SIGTERM, _handler)
        signal.signal(signal.SIGINT, _handler)


def _start_server(
    out: Path,
    state_path: Path,
    host: str,
    port: int,
    token: str,
    stop: threading.Event,
    fleet: BrowserFleet | None,
    mode: str = "cycle",
    specs_registry: SpecRegistry | None = None,
) -> DaemonHTTPServer:
    server = create_server(
        out,
        state_path,
        host,
        port,
        token,
        stop,
        fleet=fleet,
        mode=mode,
        specs_registry=specs_registry,
    )
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
    )
    thread.start()
    return server


def _serve_loop(
    server: DaemonHTTPServer,
    watcher: ConfigWatcher,
    supervisor: Supervisor,
    fleet: BrowserFleet | None,
    cfg: CrawlConfig,
    out: Path,
    state_path: Path,
    stop: threading.Event,
    cycle_sleep: float,
    seeds: tuple[str, ...],
) -> None:
    live = server.daemon_state
    try:
        while not stop.is_set():
            if not lifecycle.disk_ok(out, int(cfg.min_free_mb) * 1024 * 1024):
                live.phase = "degraded"
                stop.wait(cycle_sleep)
                continue
            live.phase = "running"
            specs = (
                live.specs_registry.snapshot()
                if live.mode == "reconcile" and live.specs_registry is not None
                else None
            )
            run_cycle(out, set(seeds), cfg, stop=stop, browser_fleet=fleet, specs=specs)
            stop.wait(cycle_sleep)
    finally:
        live.phase = "stopping"
        watcher.join()
        report = supervisor.terminate_all(timeout=10.0)
        server.shutdown()
        server.server_close()
        _final_checkpoint(out, cfg)
        live.close_handles()
        lifecycle.append_event(
            _event_log(state_path),
            "daemon.stopped",
            {"pid": os.getpid(), "terminate": report},
        )
        lifecycle.clear_service_info(state_path)
        lifecycle.clear_token(state_path)


def _prepare_bind(host: str, port: int, state_path: Path) -> int | None:
    if not policy.is_loopback_bind(host):
        return _fail(state_path, "bad_bind", f"daemon binds loopback only: {host}")
    for _attempt in range(50):
        if lifecycle.port_free(host, port):
            break
        time.sleep(0.1)
    if not lifecycle.port_free(host, port):
        return _fail(state_path, "port_in_use", f"{host}:{port} is in use")
    return None


def _launch(
    cfg: CrawlConfig,
    out: Path,
    state_path: Path,
    host: str,
    port: int,
    stop: threading.Event,
    registry: SpecRegistry | None,
    mode: str,
) -> tuple[
    DaemonHTTPServer, ConfigWatcher, Supervisor, BrowserFleet | None, threading.Event
]:
    token = lifecycle.issue_token(state_path)
    lifecycle.write_service_info(
        state_path,
        {
            "pid": os.getpid(),
            "host": host,
            "port": port,
            "out_dir": str(out),
            "started_at": time.time(),
            "proc_start": lifecycle.proc_starttime(os.getpid()),
        },
    )
    _install_signal_handlers(stop)
    supervisor = Supervisor(stop)
    fleet = _start_fleet(cfg, state_path, supervisor)
    server = _start_server(
        out, state_path, host, port, token, stop, fleet, mode, registry
    )
    if fleet is not None:
        fleet.set_close_fds([server.socket.fileno()])
    lifecycle.append_event(
        _event_log(state_path),
        "daemon.ready",
        {"pid": os.getpid(), "host": host, "port": server.daemon_state.port},
    )

    def _on_applied(report: dict[str, Any]) -> None:
        live = server.daemon_state
        live.config_version += 1
        live.restart_required = list(report.get("restart_required") or [])
        changed: dict[str, Any] = cast(dict[str, Any], report.get("changed") or {})
        if fleet is not None and "browser.browser_workers" in changed:
            fleet.resize(cfg.browser_workers)

    watcher = ConfigWatcher(
        state_path / "config.toml",
        cfg,
        _event_log(state_path),
        stop,
        on_applied=_on_applied,
    )
    watcher.start()
    return server, watcher, supervisor, fleet, stop


def _serve_main(
    out: Path,
    state_path: Path,
    host: str,
    port: int,
    cycle_sleep: float,
    seeds: tuple[str, ...],
    cfg: CrawlConfig,
    mode: str,
) -> int:
    reaped = lifecycle.reap_orphans()
    if reaped:
        lifecycle.append_event(
            _event_log(state_path),
            "daemon.orphans_reaped",
            {"pids": reaped},
        )
    bind_failed = _prepare_bind(host, port, state_path)
    if bind_failed is not None:
        return bind_failed
    failed = _run_migrations(out, state_path)
    if failed is not None:
        return failed
    resolved_mode = desired_mode(
        state_path / "config.toml", state_path / "desired", mode
    )
    stop = threading.Event()
    registry = (
        SpecRegistry(state_path / "desired", _event_log(state_path), stop)
        if resolved_mode == "reconcile"
        else None
    )
    if registry is not None:
        registry.start()
    server, watcher, supervisor, fleet, stop = _launch(
        cfg, out, state_path, host, port, stop, registry, resolved_mode
    )
    _serve_loop(
        server,
        watcher,
        supervisor,
        fleet,
        cfg,
        out,
        state_path,
        stop,
        cycle_sleep,
        tuple(seeds),
    )
    return 0


def serve(
    out_dir: Path | None = None,
    state_dir: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 6799,
    cycle_sleep: float = 30.0,
    seeds: list[str] | tuple[str, ...] = (),
    config: CrawlConfig | None = None,
    mode: str = "auto",
) -> int:
    out = Path(out_dir) if out_dir else _default_out_dir()
    state_path = Path(state_dir) if state_dir else _default_state_dir()
    try:
        with lifecycle.InstanceLock(state_path):
            cfg = config or CrawlConfig(out_dir=out, http_lane=True)
            return _serve_main(
                out, state_path, host, port, cycle_sleep, tuple(seeds), cfg, mode
            )
    except lifecycle.AlreadyRunning as e:
        sys.stderr.write(f"daemon already running (pid {e.pid})\n")
        _fail(state_path, "instance_locked", f"running pid {e.pid}")
        return 3
    except Exception as e:
        return _fail(
            state_path,
            type(e).__name__,
            str(e),
            traceback.format_exc(limit=8),
        )
