"""Guard proxy health: probe endpoints, report only healthy aliases."""

from __future__ import annotations

import socket
from urllib.parse import urlparse


def proxy_host_port(url: str) -> tuple[str, int]:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return host, int(port)


def probe_endpoint(url: str, timeout: float = 3.0) -> bool:
    host, port = proxy_host_port(url)
    if not host:
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def healthy_aliases(endpoints: list[dict[str, str]]) -> list[str]:
    return [
        str(entry.get("alias", ""))
        for entry in endpoints
        if entry.get("url") and probe_endpoint(str(entry["url"]))
    ]


def has_healthy_proxy(endpoints: list[dict[str, str]]) -> bool:
    if not endpoints:
        return True
    return any(
        entry.get("url") and probe_endpoint(str(entry["url"])) for entry in endpoints
    )


def url_for_alias(endpoints: list[dict[str, str]], alias: str) -> str | None:
    for entry in endpoints:
        if str(entry.get("alias", "")) == alias:
            url = entry.get("url")
            return str(url) if url else None
    return None
