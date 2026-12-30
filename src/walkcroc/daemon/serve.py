"""Serve lifecycle: instance lock, launch, cycle loop and shutdown."""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from walkcroc.daemon import lifecycle
from walkcroc.daemon.api.listener import DaemonHTTPServer
from walkcroc.daemon.api.live import (
    default_out_dir,
    default_state_dir,
    event_log_path,
)
from walkcroc.daemon.boot import (
    fail_start,
    final_checkpoint,
    install_signal_handlers,
    prepare_bind,
    run_migrations,
    start_fleet,
    start_server,
)
from walkcroc.daemon.browser_drain import BrowserDrainer
from walkcroc.daemon.browser_fleet import BrowserFleet
from walkcroc.daemon.rerank_worker import RerankWorker
from walkcroc.daemon.specs import Spec, SpecRegistry, desired_mode
from walkcroc.daemon.supervisor import ConfigWatcher, Supervisor
from walkcroc.kernel.config import CrawlConfig


def _publish_drain(
    server: DaemonHTTPServer,
) -> Callable[[dict[str, Any]], None]:
    def publish(stats: dict[str, Any]) -> None:
        server.daemon_state.browser_drain = stats

    return publish


def _serve_loop(
    server: DaemonHTTPServer,
    watcher: ConfigWatcher,
    supervisor: Supervisor,
    fleet: BrowserFleet | None,
    drainer: BrowserDrainer | None,
    cfg: CrawlConfig,
    out: Path,
    state_path: Path,
    stop: threading.Event,
    cycle_sleep: float,
    seeds: tuple[str, ...],
    rerank: RerankWorker | None = None,
) -> None:
    from walkcroc.bootstrap import run_cycle

    live = server.daemon_state
    threads: list[threading.Thread] = []

    def _run_spec_loop(spec_name: str, spec: Spec) -> None:
        while not stop.is_set():
            if lifecycle.disk_ok(out, int(cfg.min_free_mb) * 1024 * 1024):
                live.phase = "running"
                run_cycle(
                    out,
                    set(seeds),
                    cfg,
                    stop=stop,
                    browser_fleet=fleet,
                    specs=[spec],
                )
            stop.wait(cycle_sleep)
        _ = spec_name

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
            orchestrator = next(
                (s for s in (specs or []) if s.enabled and s.orchestrates), None
            )
            if orchestrator is not None and not threads:
                by_name = {s.name: s for s in specs or []}
                for run_name in orchestrator.orchestrates:
                    target = by_name.get(run_name)
                    if target is None or not target.enabled:
                        continue
                    thread = threading.Thread(
                        target=_run_spec_loop,
                        args=(run_name, target),
                        name=f"spec-{run_name}",
                        daemon=True,
                    )
                    thread.start()
                    threads.append(thread)
                lifecycle.append_event(
                    event_log_path(state_path),
                    "daemon.orchestrating",
                    {"runs": list(orchestrator.orchestrates)},
                )
                while not stop.is_set():
                    stop.wait(1.0)
                break
            run_cycle(out, set(seeds), cfg, stop=stop, browser_fleet=fleet, specs=specs)
            stop.wait(cycle_sleep)
        for thread in threads:
            thread.join(timeout=10.0)
    finally:
        live.phase = "stopping"
        watcher.join()
        if rerank is not None:
            rerank.join(timeout=10.0)
        if drainer is not None:
            drainer.join(timeout=10.0)
        report = supervisor.terminate_all(timeout=10.0)
        server.shutdown()
        server.server_close()
        final_checkpoint(out, cfg)
        live.close_handles()
        lifecycle.append_event(
            event_log_path(state_path),
            "daemon.stopped",
            {"pid": os.getpid(), "terminate": report},
        )
        lifecycle.clear_service_info(state_path)
        lifecycle.clear_token(state_path)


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
    DaemonHTTPServer,
    ConfigWatcher,
    Supervisor,
    BrowserFleet | None,
    BrowserDrainer | None,
    threading.Event,
    RerankWorker | None,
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
    install_signal_handlers(stop)
    supervisor = Supervisor(stop)
    fleet = start_fleet(cfg, state_path, supervisor)
    server = start_server(
        out,
        state_path,
        host,
        port,
        token,
        stop,
        fleet,
        mode,
        registry,
        timezone=cfg.timezone,
        config=cfg,
    )
    if fleet is not None:
        inherited = [server.socket.fileno()]
        if lock_fd is not None:
            inherited.append(lock_fd)
        fleet.set_close_fds(inherited)
    drainer = None
    if fleet is not None:
        live = server.daemon_state
        drainer = BrowserDrainer(
            out,
            cfg,
            live.frontier,
            live.graph,
            fleet,
            stop,
            event_log=event_log_path(state_path),
            on_stats=_publish_drain(server),
            limit=int(cfg.browser_batch_pages),
        )
        cfg.browser_drainer = True
        drainer.start()
    rerank: RerankWorker | None = None
    if registry is not None:
        registry.reload(stable_ok=True)
        registry.reload(stable_ok=True)
    live_specs = registry.snapshot() if registry is not None else []
    if any(
        s.enabled and (s.behaviours.get("intel_rerank") or s.orchestrates)
        for s in live_specs
    ):
        live = server.daemon_state

        def _publish_rerank(stats: dict[str, Any]) -> None:
            live.rerank = stats

        rerank = RerankWorker(
            out,
            cfg,
            live.frontier,
            live.graph,
            stop,
            event_log=event_log_path(state_path),
            on_stats=_publish_rerank,
        )
        supervisor.on_shutdown(rerank.join)
        rerank.start()
        lifecycle.append_event(
            event_log_path(state_path), "rerank.worker_started", {"role": "rerank"}
        )
    lifecycle.append_event(
        event_log_path(state_path),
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
        if "daemon.timezone" in changed:
            live.timezone = str(changed["daemon.timezone"][1])

    watcher = ConfigWatcher(
        state_path / "config.toml",
        cfg,
        event_log_path(state_path),
        stop,
        on_applied=_on_applied,
    )
    watcher.start()
    return server, watcher, supervisor, fleet, drainer, stop, rerank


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
    reaped = lifecycle.reap_orphans(state_path)
    if reaped:
        lifecycle.append_event(
            event_log_path(state_path),
            "daemon.orphans_reaped",
            {"pids": reaped},
        )
    bind_failed = prepare_bind(host, port, state_path)
    if bind_failed is not None:
        return bind_failed
    failed = run_migrations(out, state_path)
    if failed is not None:
        return failed
    resolved_mode = desired_mode(
        state_path / "config.toml", state_path / "desired", mode
    )
    stop = threading.Event()
    registry = (
        SpecRegistry(state_path / "desired", event_log_path(state_path), stop)
        if resolved_mode == "reconcile"
        else None
    )
    if registry is not None:
        registry.start()
    server, watcher, supervisor, fleet, drainer, stop, rerank = _launch(
        cfg, out, state_path, host, port, stop, registry, resolved_mode, lock_fd
    )
    _serve_loop(
        server,
        watcher,
        supervisor,
        fleet,
        drainer,
        cfg,
        out,
        state_path,
        stop,
        cycle_sleep,
        tuple(seeds),
        rerank,
    )
    return 0


def _env_token(cfg: CrawlConfig) -> None:
    import os

    token = os.environ.get("WALKCROC_GITHUB_TOKEN")
    if token and not cfg.github_token:
        cfg.github_token = token
    ph = os.environ.get("WALKCROC_PRODUCT_HUNT_TOKEN")
    if ph and not cfg.seeds_product_hunt_token:
        cfg.seeds_product_hunt_token = ph
    ua = os.environ.get("WALKCROC_SEC_USER_AGENT")
    if ua and not cfg.seeds_formd_user_agent:
        cfg.seeds_formd_user_agent = ua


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
    out = Path(out_dir) if out_dir else default_out_dir()
    state_path = Path(state_dir) if state_dir else default_state_dir()
    try:
        with lifecycle.InstanceLock(state_path) as lock:
            cfg = config or CrawlConfig(out_dir=out, http_lane=True)
            _env_token(cfg)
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
        fail_start(state_path, "instance_locked", f"running pid {e.pid}")
        return 3
    except Exception as e:
        return fail_start(
            state_path,
            type(e).__name__,
            str(e),
            traceback.format_exc(limit=8),
        )
