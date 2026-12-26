"""Seed behaviours for the http walk: starting pages and outbound domains."""

from walkcroc.slices.http_walk.seeds.links import seed_from_links
from walkcroc.slices.http_walk.seeds.pages import (
    base_candidates,
    discover_sitemap_urls,
    parse_sitemap_text,
    seed_urls,
)

__all__ = [
    "base_candidates",
    "discover_sitemap_urls",
    "parse_sitemap_text",
    "seed_from_links",
    "seed_urls",
]
