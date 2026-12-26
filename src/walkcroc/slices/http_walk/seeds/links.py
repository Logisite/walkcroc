"""Outbound-link seeding: register new domains behind priority links."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable
from urllib.parse import urlparse

from walkcroc.kernel.context import SliceContext
from walkcroc.kernel.scheduling.domains import is_denylisted, registrable_domain


def _emit_seed_event(
    ctx: SliceContext, domain: str, source_domain: str, page_url: str
) -> None:
    entry = {
        "ts": time.time(),
        "event": "seed.discovered",
        "domain": domain,
        "source_domain": source_domain,
        "page_url": page_url,
        "source": page_url,
    }
    with (ctx.out_dir / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")
        fh.flush()


def seed_from_links(
    ctx: SliceContext,
    links: Iterable[str],
    host: str,
    source_domain: str,
    page_url: str,
    priority_re: re.Pattern[str],
) -> int:
    """Register new registrable domains behind priority-path outbound links."""
    cfg = ctx.config
    if not cfg.link_seeding:
        return 0
    source_registrable = registrable_domain(host or source_domain)
    seeded = 0
    for href in links:
        if seeded >= cfg.link_seed_max_per_page:
            break
        cycle_total = int(ctx.metrics.get("link_seeds_this_cycle", 0))
        if cycle_total >= cfg.link_seed_max_per_cycle:
            break
        parsed = urlparse(href)
        link_host = (parsed.hostname or "").lower()
        if not link_host or link_host == host or link_host.endswith("." + host):
            continue
        path = parsed.path or "/"
        if not priority_re.search(path):
            continue
        if any(path.startswith(p) for p in cfg.skip_path_prefixes):
            continue
        registrable = registrable_domain(link_host)
        if registrable == source_registrable:
            continue
        if is_denylisted(registrable, link_host, cfg.link_seed_denylist):
            continue
        if ctx.frontier.seen(href) or ctx.frontier.known_domain(registrable):
            continue
        if ctx.frontier.register_domains([registrable]) == 0:
            continue
        ctx.graph.add_edge(
            "domain",
            source_registrable,
            "links_to",
            "domain",
            registrable,
            page_url,
        )
        _emit_seed_event(ctx, registrable, source_registrable, page_url)
        seeded += 1
        ctx.metrics["link_seeds_this_cycle"] = cycle_total + 1
    return seeded
