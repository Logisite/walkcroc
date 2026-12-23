"""Shared test setup: sister source path and a loopback-only network guard."""

import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

_LOOPBACK = {"127.0.0.1", "::1", "localhost", None}


class InternetBlockedError(RuntimeError):
    """A test tried to reach or resolve a non-loopback host."""


@pytest.fixture(autouse=True)
def _loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly on any non-loopback network use (no unbudgeted traffic)."""
    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo

    def guarded_connect(self: socket.socket, address: object) -> None:
        host = address[0] if isinstance(address, tuple) and address else None
        if self.family in (socket.AF_INET, socket.AF_INET6) and host not in _LOOPBACK:
            msg = f"test tried to reach {address!r}: internet is blocked"
            raise InternetBlockedError(msg)
        real_connect(self, address)

    def guarded_getaddrinfo(host: object, *args: object, **kwargs: object) -> object:
        if host not in _LOOPBACK:
            msg = f"test tried to resolve {host!r}: internet is blocked"
            raise InternetBlockedError(msg)
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)
