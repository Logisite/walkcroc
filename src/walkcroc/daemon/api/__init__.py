"""Daemon app: loopback API plus serve lifecycle."""

from __future__ import annotations

from walkcroc.daemon.api.listener import DaemonHTTPServer, create_server
from walkcroc.daemon.api.live import DaemonState
from walkcroc.daemon.api.routes import create_app
from walkcroc.daemon.api.version import VERSION

__all__ = [
    "VERSION",
    "DaemonHTTPServer",
    "DaemonState",
    "create_app",
    "create_server",
]
