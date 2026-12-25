"""Uvicorn-backed loopback HTTP server handle."""

from __future__ import annotations

import socket
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

import uvicorn
from fastapi import FastAPI

from walkcroc.daemon.api.live import DaemonState
from walkcroc.daemon.api.routes import create_app
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB

if TYPE_CHECKING:
    from walkcroc.daemon.browser_fleet import BrowserFleet
    from walkcroc.daemon.specs import SpecRegistry
    from walkcroc.kernel.config import CrawlConfig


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
    timezone: str = "UTC",
    config: CrawlConfig | None = None,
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
        timezone=timezone,
        specs_registry=specs_registry,
        crawl_config=config,
    )
    fastapi_app = create_app(state)
    return DaemonHTTPServer(fastapi_app, host, port, state)
