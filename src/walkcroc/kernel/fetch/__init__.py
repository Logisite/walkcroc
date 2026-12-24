"""Fetch package: extraction, transport, robots, proxy guard."""

from walkcroc.kernel.fetch.extract import (
    FoundEmail,
    PageExtraction,
    extract_document,
    extract_from_html,
    extract_from_pdf,
    is_pdf,
    pdf_text,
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
    "extract_document",
    "extract_from_html",
    "extract_from_pdf",
    "has_healthy_proxy",
    "healthy_aliases",
    "is_pdf",
    "pdf_text",
    "probe_endpoint",
    "proxy_host_port",
    "url_for_alias",
]
