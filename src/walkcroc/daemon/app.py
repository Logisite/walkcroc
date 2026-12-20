"""Daemon app: loopback API plus serve lifecycle (lock, token, cycles)."""

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import threading
import time
import traceback
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.responses import Response

from walkcroc.bootstrap import checkpoint, run_cycle
from walkcroc.daemon import lifecycle, policy
from walkcroc.daemon.browser_fleet import BrowserFleet
from walkcroc.daemon.migrator import run_migrations as schema_migrate
from walkcroc.daemon.specs import SpecRegistry, desired_mode, parse_spec_text
from walkcroc.daemon.supervisor import ConfigWatcher, Supervisor
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.graph.analysis import (
    communities as graph_communities,
)
from walkcroc.kernel.graph.analysis import (
    personalized_pagerank,
)
from walkcroc.kernel.graph.analysis import shortest_path as graph_shortest_path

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


class HealthOut(BaseModel):
    status: str
    service: str
    phase: str
    config_version: int
    restart_required: list[str]
    version: str
    pid: int
    uptime: float


class PlanRequest(BaseModel):
    spec: str


def _emails_payload(
    state: DaemonState, domain: str, limit: int, offset: int
) -> dict[str, Any]:
    graph = state.graph or GraphDB(state.out_dir / "graph.db")
    if domain:
        prov = {str(row["email"]): row["found_on"] for row in graph.export_emails()}
        base = graph.emails_for_domain(domain)
        rows: list[dict[str, Any]] = [
            {**r, "found_on": prov.get(str(r.get("email", "")), [])} for r in base
        ]
    else:
        rows = graph.export_emails()
    return {
        "domain": domain,
        "total": len(rows),
        "emails": rows[offset : offset + limit],
    }


def _tree_payload(state: DaemonState, domain: str) -> dict[str, Any]:
    frontier = state.frontier or Frontier(state.out_dir / "frontier.db")
    queued = frontier.queued_urls(domain) if domain else []
    status = frontier.domain_status(domain) if domain else None
    return {
        "domain": domain,
        "status": status,
        "total_queued": len(queued),
        "queued": [
            {"url": url, "priority": pri, "depth": depth}
            for pri, url, depth in queued[:500]
        ],
    }


def _selector_counts(spec: Any, frontier: Frontier | None) -> dict[str, int]:
    if frontier is None:
        return {}
    counts: dict[str, int] = {}
    for selector in spec.selectors:
        if selector == "yielding":
            counts[selector] = len(frontier.yielding_domains(limit=100_000))
        elif selector == "browser_queue":
            counts[selector] = len(frontier.read_browser_queue())
        else:
            counts[selector] = sum(
                1
                for d in frontier.pending_domains(limit=100_000)
                if frontier.domain_status(d) == selector
            )
    return counts


def _plan_payload(state: DaemonState, text: str) -> tuple[dict[str, Any], int]:
    spec, errors = parse_spec_text(text, source="plan")
    if spec is None:
        return {"valid": False, "errors": errors}, 400
    frontier = state.frontier
    targets: list[dict[str, Any]] = [
        {
            "domain": domain,
            "status": frontier.domain_status(domain) if frontier else None,
        }
        for domain in spec.domains
    ]
    selector_counts = _selector_counts(spec, frontier)
    batch = int(spec.caps.get("browser_batch_pages") or 20)
    queue_len = len(frontier.read_browser_queue()) if frontier else 0
    projected = len(targets) + (queue_len + batch - 1) // max(1, batch)
    return {
        "valid": True,
        "name": spec.name,
        "kind": spec.kind,
        "targets": targets,
        "selectors": selector_counts,
        "projected_quanta": projected,
    }, 200


def create_app(state: DaemonState) -> FastAPI:
    app = FastAPI(title="walkcroc", version=VERSION)
    semaphore = threading.Semaphore(16)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
        del request
        return JSONResponse(status_code=exc.status_code, content={"error": exc.detail})

    @app.middleware("http")
    async def _middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        request_id = uuid.uuid4().hex
        if not semaphore.acquire(blocking=False):
            return JSONResponse(
                status_code=503,
                content={"error": "saturated"},
                headers={"X-Request-Id": request_id},
            )
        try:
            response = await call_next(request)
        except Exception as e:
            lifecycle.append_event(
                _event_log(state.state_dir),
                "daemon.handler_error",
                {"detail": f"{type(e).__name__}: {e}"[:300]},
            )
            return JSONResponse(
                status_code=500,
                content={"error": "internal"},
                headers={"X-Request-Id": request_id},
            )
        finally:
            semaphore.release()
        response.headers["X-Request-Id"] = request_id
        return response

    def require_auth(request: Request) -> None:
        expected = lifecycle.read_token(state.state_dir) or ""
        reason = policy.authorize(
            request.headers.get("Authorization"),
            request.headers.get("Host", ""),
            expected,
            state.port,
        )
        if reason is not None:
            lifecycle.append_event(
                _event_log(state.state_dir),
                "auth.failed",
                {"reason": reason, "path": request.url.path},
            )
            status = 403 if reason == "bad_host" else 401
            raise HTTPException(status_code=status, detail=reason)

    @app.get("/api/health", response_model=HealthOut)
    def health() -> HealthOut:
        return HealthOut(
            status="ok",
            service="walkcroc",
            phase=state.phase,
            config_version=state.config_version,
            restart_required=state.restart_required,
            version=VERSION,
            pid=os.getpid(),
            uptime=round(time.time() - state.started_at, 3),
        )

    @app.get("/api/ready")
    def ready(request: Request) -> JSONResponse:
        require_auth(request)
        db_ok = state.frontier.probe_write() if state.frontier else False
        fleet = state.fleet
        fleet_ok = fleet is None or (
            fleet.stats()["alive"] >= 1 and not fleet.stats()["unavailable"]
        )
        is_ready = db_ok and fleet_ok and state.phase == "running"
        return JSONResponse(
            status_code=200 if is_ready else 503,
            content={
                "ready": is_ready,
                "checks": {"db": db_ok, "fleet": fleet_ok},
                "phase": state.phase,
            },
        )

    @app.get("/api/stats")
    def stats(request: Request) -> dict[str, Any]:
        require_auth(request)
        snap = _snapshot(state)
        return {"frontier": snap["frontier"], "graph": snap["graph"]}

    @app.get("/api/emails")
    def emails(
        request: Request, domain: str = "", limit: int = 100, offset: int = 0
    ) -> dict[str, Any]:
        require_auth(request)
        return _emails_payload(state, domain, min(1000, limit), max(0, offset))

    @app.get("/api/neighbors")
    def neighbors(
        request: Request,
        label: str = "",
        kind: str | None = None,
        hops: int = 1,
    ) -> JSONResponse:
        require_auth(request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        if not label:
            return JSONResponse(
                status_code=404, content={"error": "not_found", "label": label}
            )
        if hops and hops > 1:
            found_hops = graph.multi_hop_neighbors(label, kind or None, hops, 200)
            if found_hops is None:
                return JSONResponse(
                    status_code=404, content={"error": "not_found", "label": label}
                )
            return JSONResponse(status_code=200, content=found_hops)
        found = graph.neighborhood(label, kind or None)
        if found is None:
            return JSONResponse(
                status_code=404, content={"error": "not_found", "label": label}
            )
        return JSONResponse(status_code=200, content=found)

    @app.get("/api/graph/pagerank")
    def graph_pagerank(
        request: Request, label: str = "", kind: str | None = None, top: int = 20
    ) -> JSONResponse:
        require_auth(request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        found = personalized_pagerank(graph, label, kind or None, max(1, min(200, top)))
        if found is None:
            return JSONResponse(
                status_code=404, content={"error": "not_found", "label": label}
            )
        return JSONResponse(status_code=200, content=found)

    @app.get("/api/graph/communities")
    def graph_communities_ep(request: Request, limit: int = 20) -> dict[str, Any]:
        require_auth(request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        return graph_communities(graph, max(1, min(200, limit)))

    @app.get("/api/graph/path")
    def graph_path_ep(
        request: Request,
        from_label: str = "",
        to_label: str = "",
        from_kind: str | None = None,
        to_kind: str | None = None,
    ) -> JSONResponse:
        require_auth(request)
        graph = state.graph or GraphDB(state.out_dir / "graph.db")
        found = graph_shortest_path(
            graph, from_label, to_label, from_kind or None, to_kind or None
        )
        if found is None:
            return JSONResponse(
                status_code=404,
                content={"error": "not_found", "from": from_label, "to": to_label},
            )
        return JSONResponse(status_code=200, content=found)

    @app.get("/api/tree")
    def tree(request: Request, domain: str = "") -> dict[str, Any]:
        require_auth(request)
        return _tree_payload(state, domain)

    @app.get("/api/watch")
    def watch(request: Request) -> dict[str, Any]:
        require_auth(request)
        return _snapshot(state)

    @app.get("/api/status")
    def status(request: Request) -> dict[str, Any]:
        require_auth(request)
        return {
            "mode": state.mode,
            "config_version": state.config_version,
            "restart_required": state.restart_required,
            "specs": _spec_summaries(state, _snapshot(state)),
        }

    @app.post("/api/plan")
    def plan(request: Request, body: PlanRequest) -> JSONResponse:
        require_auth(request)
        payload, status = _plan_payload(state, body.spec)
        return JSONResponse(status_code=status, content=payload)

    @app.post("/api/stop")
    def stop(request: Request) -> dict[str, Any]:
        require_auth(request)
        if state.phase in ("draining", "stopping", "stopped"):
            return {"stopping": True, "phase": state.phase}
        state.phase = "draining"
        state.stop.set()
        return {"stopping": True, "phase": state.phase}

    return app


class DaemonHTTPServer:
    """Uvicorn-backed handle keeping the old server surface for callers."""

    daemon_state: DaemonState

    def __init__(self, app: FastAPI, host: str, port: int, state: DaemonState) -> None:
        self.daemon_state = state
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((host, port))
        self._sock.listen(128)
        self.server_address = (host, int(self._sock.getsockname()[1]))
        state.port = self.server_address[1]
        config = uvicorn.Config(
            app,
            fd=self._sock.fileno(),
            log_level="warning",
            access_log=False,
            limit_concurrency=16,
            timeout_keep_alive=10,
        )
        self._server = uvicorn.Server(config)

    @property
    def socket(self) -> socket.socket:
        return self._sock

    def serve_forever(self, poll_interval: float = 0.1) -> None:
        del poll_interval
        self._server.run()

    def shutdown(self) -> None:
        self._server.should_exit = True

    def server_close(self) -> None:
        with suppress(OSError):
            self._sock.close()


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
    fastapi_app = create_app(state)
    return DaemonHTTPServer(fastapi_app, host, port, state)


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


def _provision_browser(state_path: Path, supervisor: Supervisor) -> None:
    """Fetch the paired browser when missing (the host this daemon runs on)."""
    from walkcroc.slices.browser_walk import browser_ready, fetch_browser_module

    if browser_ready():
        return
    module = fetch_browser_module()
    if module is None:
        lifecycle.append_event(_event_log(state_path), "browser.package_missing", {})
        return
    try:
        rc = supervisor.run(
            [sys.executable, "-m", module, "fetch"],
            timeout=900,
        )
    except OSError as e:
        lifecycle.append_event(
            _event_log(state_path),
            "browser.provision_failed",
            {"error": str(e)[:300]},
        )
        return
    lifecycle.append_event(
        _event_log(state_path),
        "browser.provisioned",
        {"argv": ["-m", module, "fetch"], "rc": rc, "present": browser_ready()},
    )


def _start_fleet(
    cfg: CrawlConfig, state_path: Path, supervisor: Supervisor
) -> BrowserFleet | None:
    if not cfg.browser_lane:
        return None
    if cfg.browser_provision:
        _provision_browser(state_path, supervisor)
    fleet = BrowserFleet(cfg.browser_workers, event_log=_event_log(state_path))
    fleet.set_proxies(list(getattr(cfg, "proxy_endpoints", []) or []))
    fleet.set_profiles(list(getattr(cfg, "browser_profiles", []) or []))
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
    lock_fd: int | None = None,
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
        inherited = [server.socket.fileno()]
        if lock_fd is not None:
            inherited.append(lock_fd)
        fleet.set_close_fds(inherited)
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
    lock_fd: int | None = None,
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
        cfg, out, state_path, host, port, stop, registry, resolved_mode, lock_fd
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
        with lifecycle.InstanceLock(state_path) as lock:
            cfg = config or CrawlConfig(out_dir=out, http_lane=True)
            return _serve_main(
                out,
                state_path,
                host,
                port,
                cycle_sleep,
                tuple(seeds),
                cfg,
                mode,
                lock.fileno(),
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
