"""Fetch package: extraction, transport, robots, proxy guard."""

from walkcroc.kernel.fetch.extract import (
    FoundEmail,
    PageExtraction,
    extract_from_html,
)
from walkcroc.kernel.fetch.fetcher import Fetcher, FetchResult
from walkcroc.kernel.fetch.proxyguard import (
    has_healthy_proxy,
    healthy_aliases,
    probe_endpoint,
    proxy_host_port,
    url_for_alias,
)
from walkcroc.kernel.fetch.robots import RobotsCache

__all__ = [
    "FetchResult",
    "Fetcher",
    "FoundEmail",
    "PageExtraction",
    "RobotsCache",
    "extract_from_html",
    "has_healthy_proxy",
    "healthy_aliases",
    "probe_endpoint",
    "proxy_host_port",
    "url_for_alias",
]
