# 50: Seed source — Common Crawl domain datasets

**What to build:** Add `slices/seed_discovery/commoncrawl.py`: a driven adapter over Common Crawl's domain-level datasets ( crawl host/domain index ), yielding candidate registrable domains that exist in the web graph but in none of our lists. This is distinct from http_walk's Common Crawl *page* seeds (inside known domains): this adapter does domain-level discovery, and the split is documented here so the two CC uses don't silently merge.

Flow: read the configured crawl's host/domain dataset in bounded slices (never the whole index in memory — stream and cap), extract registrable domains for the configured TLDs, drop known/denylisted via kernel policy, validate through the shared `register.py` pipeline (HTTP 200 + MX when validation is on), register survivors with `discovered_via` edges citing the dataset record. Volume is enormous; the caps are the feature.

**Blocked by:** 45

**Status:** ready-for-agent

**Configuration (hot-reloadable):**

- `seeds.sources` += `"commoncrawl"` to enable
- `seeds.commoncrawl_crawl = "latest"` — named crawl or `latest`; resolved at runtime via the CC index endpoint
- `seeds.commoncrawl_tlds = ["io", "dev", "ai", "tech", "app", "co"]` — endings worth mining
- `seeds.commoncrawl_max_per_cycle = 100` — candidates considered per cycle (stream stops at the cap)
- `seeds.commoncrawl_base_url` — defaults to data.commoncrawl.org, fixture-pointable in tests

**Architecture notes:** Common Crawl ends up queried from two slices (http_walk page seeds via the URL index, this adapter via domain datasets) — different endpoints, different purposes, documented here as a deliberate exception to one-owner-per-system, to be revisited if either side grows to need the other's endpoint. Dataset reads are streamed and capped; a full-index scan in a cycle is a bug, guarded by the candidate cap and a byte budget.


**Provenance and full stats (required in every source):**

`register.register_candidates` writes, for each newly registered domain:
- `frontier.domains` row (`pending`), plus a `domain` node in the graph
- `discovered_via` edge: `new_domain ← (source=<record URL>, ts)` — no edge for duplicates
- `seed.discovered` event in `events.jsonl`: `{ts, event, domain, via, source, source_domain?, considered, accepted, rejected: {denylisted, known, hosted, invalid, validation_failed, cap}}`
- per-source cycle stats in `ctx.metrics["seed_sources"][via]`: `considered`, `accepted`, `rejected` by reason, `errors`, `duration_s`, `last_error`

`GET /api/watch` and `walkcroc stats` therefore show, per source: how many candidates were considered, accepted, and why the rest were rejected, plus the provenance URL of every registration through `discovered_via`. No raw SQL needed. Source-specific provenance fields are listed below.

Replacement research: CDX `index.commoncrawl.org/...-index` returned 504 on the wildcard query, but **direct data.commoncrawl.org endpoints work**: `https://data.commoncrawl.org/cc-index/collections/CC-MAIN-2026-51/indexes/cdx-00000.gz` (200, 892 MB) and `https://data.commoncrawl.org/cc-index/table/cc-main/warc/crawl=CC-MAIN-2026-17/subset=warc/part-00000-...c000.gz.parquet` (200, 579 MB). Prefer streaming individual CDX gzip shards with a byte cap over the flaky CDX wildcard API; DuckDB HTTP Parquet remains an option for columnar domain queries. Provenance: `via = "commoncrawl"`, `source = exact shard URL`, `source_domain = url_host_registered_domain / SURT host`.

- [ ] Loopback CC fixture (trimmed host-dataset slice): unknown domains register with provenance; known/denylisted/TLD-filtered domains never do
- [ ] Streaming read honours byte and candidate caps — verified against a fixture larger than the cap
- [ ] Crawl selection (`latest` vs pinned) and caps hot-reload from `[seeds]` config; schema test covers the new keys
- [ ] Gate (lint, module-size, contract, tests) passes
