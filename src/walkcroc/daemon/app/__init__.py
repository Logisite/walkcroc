"""Daemon app: loopback API plus serve lifecycle."""

from __future__ import annotations

from walkcroc.daemon.app.api import create_app
from walkcroc.daemon.app.serve import serve
from walkcroc.daemon.app.server import DaemonHTTPServer, create_server
from walkcroc.daemon.app.state import DaemonState
from walkcroc.daemon.app.version import VERSION

__all__ = [
    "VERSION",
    "DaemonHTTPServer",
    "DaemonState",
    "create_app",
    "create_server",
    "serve",
]
