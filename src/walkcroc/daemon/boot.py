"""Daemon boot mechanics: bind, migrations, fleet, signals and server."""

from __future__ import annotations

import os
import signal
import sys
import threading
import time
import traceback
from contextlib import suppress
from typing import TYPE_CHECKING

from walkcroc.daemon import lifecycle
from walkcroc.daemon.api.listener import DaemonHTTPServer, create_server
from walkcroc.daemon.api.live import event_log_path
from walkcroc.daemon.browser_fleet import BrowserFleet
from walkcroc.daemon.migrator import run_migrations as schema_migrate
from walkcroc.daemon.specs import SpecRegistry
from walkcroc.daemon.supervisor import Supervisor
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB

if TYPE_CHECKING:
    from pathlib import Path

    from walkcroc.kernel.config import CrawlConfig


def fail_start(state_dir: Path, reason: str, detail: str, tb: str = "") -> int:
    lifecycle.append_event(
        event_log_path(state_dir),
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


def run_migrations(out: Path, state_path: Path) -> int | None:
    try:
        report = schema_migrate(out)
    except Exception as e:
        return fail_start(
            state_path,
            "migration_failed",
            f"{type(e).__name__}: {e}",
            traceback.format_exc(limit=8),
        )
    if report["migrated"]:
        lifecycle.append_event(event_log_path(state_path), "daemon.migrated", report)
    return None


def final_checkpoint(out: Path, cfg: CrawlConfig) -> None:
    from walkcroc.bootstrap import checkpoint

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


def ensure_browser(cfg: CrawlConfig, state_path: Path, supervisor: Supervisor) -> bool:
    """Verify the paired browser at init and fetch it when configured to."""
    from walkcroc.slices.browser_walk import browser_ready, fetch_browser_module

    if browser_ready():
        return True
    log = event_log_path(state_path)
    lifecycle.append_event(log, "browser.missing", {})
    if not cfg.browser_provision:
        lifecycle.append_event(log, "browser.provision_skipped", {"reason": "disabled"})
        return False
    module = fetch_browser_module()
    if module is None:
        lifecycle.append_event(log, "browser.package_missing", {})
        return False
    import fcntl
    import time

    argv = ["-m", module, "fetch"]
    lock_path = state_path / "browser-provision.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("w") as lock_fh:
        fcntl.flock(lock_fh, fcntl.LOCK_EX)
        for attempt in range(3):
            if browser_ready():
                return True
            lifecycle.append_event(
                log, "browser.provisioning", {"argv": argv, "attempt": attempt + 1}
            )
            try:
                rc = supervisor.run(
                    [sys.executable, "-m", module, "fetch"], timeout=900
                )
            except OSError as e:
                lifecycle.append_event(
                    log, "browser.provision_failed", {"error": str(e)[:300]}
                )
                rc = -1
            present = browser_ready()
            lifecycle.append_event(
                log,
                "browser.provisioned",
                {"argv": argv, "rc": rc, "present": present, "attempt": attempt + 1},
            )
            if present:
                return True
            if attempt < 2:
                time.sleep(10 * (2**attempt))
    return False


def start_fleet(
    cfg: CrawlConfig, state_path: Path, supervisor: Supervisor
) -> BrowserFleet | None:
    if not cfg.browser_lane:
        return None
    if not ensure_browser(cfg, state_path, supervisor):
        lifecycle.append_event(
            event_log_path(state_path),
            "browser.fleet_skipped",
            {"reason": "binary_missing"},
        )
        return None
    fleet = BrowserFleet(cfg.browser_workers, event_log=event_log_path(state_path))
    fleet.set_proxies(list(getattr(cfg, "proxy_endpoints", []) or []))
    fleet.set_profiles(list(getattr(cfg, "browser_profiles", []) or []))
    fleet.set_block_webgl(bool(getattr(cfg, "block_webgl", False)))
    fleet.start()
    supervisor.on_shutdown(fleet.shutdown)
    return fleet


def install_signal_handlers(stop: threading.Event) -> None:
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


def start_server(
    out: Path,
    state_path: Path,
    host: str,
    port: int,
    token: str,
    stop: threading.Event,
    fleet: BrowserFleet | None,
    mode: str = "cycle",
    specs_registry: SpecRegistry | None = None,
    timezone: str = "UTC",
    config: CrawlConfig | None = None,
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
        timezone=timezone,
        config=config,
    )
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True
    )
    thread.start()
    return server


def prepare_bind(host: str, port: int, state_path: Path) -> int | None:
    from walkcroc.daemon import policy

    if not policy.is_loopback_bind(host):
        return fail_start(state_path, "bad_bind", f"daemon binds loopback only: {host}")
    for _attempt in range(50):
        if lifecycle.port_free(host, port):
            break
        time.sleep(0.1)
    if not lifecycle.port_free(host, port):
        return fail_start(state_path, "port_in_use", f"{host}:{port} is in use")
    return None
