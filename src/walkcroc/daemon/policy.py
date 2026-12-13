"""Daemon policy: pure loopback, token, and shutdown-order decisions."""

from __future__ import annotations

import hmac

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
RESTART_REQUIRED_FIELDS = frozenset({"daemon.host", "daemon.port", "daemon.mode"})
SHUTDOWN_ORDER = (
    "stop_accepting_cycles",
    "signal_slices",
    "join_workers",
    "checkpoint",
    "release_lock",
    "clear_token",
)


def is_loopback_bind(host: str) -> bool:
    return host in LOOPBACK_HOSTS or host.startswith("127.")


def parse_host_header(host_header: str) -> tuple[str, int | None]:
    raw = (host_header or "").strip()
    if raw.startswith("["):
        end = raw.find("]")
        name = raw[1:end] if end > 0 else raw
        rest = raw[end + 1 :] if end > 0 else ""
        return name, int(rest[1:]) if rest.startswith(":") and rest[
            1:
        ].isdigit() else None
    if ":" in raw:
        name, _, port = raw.rpartition(":")
        return name, int(port) if port.isdigit() else None
    return raw, None


def host_allowed(host_header: str, bound_port: int) -> bool:
    name, port = parse_host_header(host_header)
    if name not in LOOPBACK_HOSTS and not name.startswith("127."):
        return False
    return port is None or port == bound_port


def token_ok(provided: str | None, expected: str) -> bool:
    return bool(provided) and bool(expected) and hmac.compare_digest(provided, expected)


def authorize(
    authorization: str | None,
    host_header: str,
    token: str,
    bound_port: int,
) -> str | None:
    """Return None when authorized, else the failure reason."""
    if not host_allowed(host_header, bound_port):
        return "bad_host"
    provided = None
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not token_ok(provided, token):
        return "bad_token"
    return None
