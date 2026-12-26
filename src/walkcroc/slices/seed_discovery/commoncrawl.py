"""Common Crawl domain seed source: streaming CDX gzip shards."""

from __future__ import annotations

import gzip
import json
from typing import Any, cast
from urllib.parse import urlparse

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.seed_discovery.register import register_candidates


def _shard_urls(ctx: SliceContext) -> list[str]:
    cfg = ctx.config
    base = str(getattr(cfg, "seeds_commoncrawl_base_url", "")).rstrip("/")
    return [base] if base else []


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    cfg = ctx.config
    max_bytes = int(getattr(cfg, "seeds_cc_max_bytes", 2_000_000))
    tlds = set(
        getattr(cfg, "seeds_commoncrawl_tlds", ["io", "dev", "ai", "tech", "app", "co"])
    )
    urls = _shard_urls(ctx)
    candidates: list[str] = []
    for shard in urls:
        try:
            with (
                httpx.Client(timeout=30) as client,
                client.stream("GET", shard) as resp,
            ):
                resp.raise_for_status()
                raw = bytearray()
                for chunk in resp.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > max_bytes:
                        break
            text = gzip.decompress(bytes(raw)).decode("utf-8", "ignore")
        except Exception as e:
            result.errors += 1
            ctx.log_failure("seeds:commoncrawl", shard, f"{type(e).__name__}: {e}")
            continue
        for line in text.splitlines()[: int(getattr(cfg, "seeds_cc_max_lines", 5000))]:
            try:
                record = cast(dict[str, Any], json.loads(line))
            except (ValueError, TypeError):
                result.skipped += 1
                continue
            url = str(record.get("url") or "")
            host = (urlparse(url).hostname or "").lower()
            if host.count(".") >= 1 and host.rsplit(".", 1)[-1] in tlds:
                candidates.append(url)
            if len(candidates) >= int(
                getattr(cfg, "seeds_max_per_source_per_cycle", 100)
            ):
                break
    tld_allow = list(tlds)
    filtered = [
        url
        for url in candidates
        if (urlparse(url).hostname or "").lower().rsplit(".", 1)[-1] in tld_allow
    ]
    accepted = register_candidates(
        ctx,
        filtered,
        via="commoncrawl",
        source_url=urls[0] if urls else "commoncrawl",
        max_total=int(getattr(cfg, "seeds_max_per_source_per_cycle", 100)),
        validate=bool(getattr(cfg, "seeds_validate", True)),
    )
    result.pages += len(candidates)
    result.emails += accepted
    return result
