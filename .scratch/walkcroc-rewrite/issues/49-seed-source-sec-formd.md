# 49: Seed source — SEC Form D filings

**What to build:** Add `slices/seed_discovery/formd.py`: a driven adapter over SEC EDGAR Form D filings (every US private raise is public). This is the highest-quality signal of the six sources — real money raised — and the hardest matching problem: filings name companies, not domains.

Flow: query EDGAR full-text/filtered Form D index for the lookback window (bounded date range, capped pages), take issuer names, then resolve name → domain by candidate generation (slugified name over configured TLDs) with **mandatory validation**: a candidate registers only when it resolves, serves HTTP 200, and passes the shared pipeline. Unresolved names are recorded as events, never guessed into the frontier. EDGAR requires a declared User-Agent; it is injected by bootstrap from `WALKCROC_SEC_USER_AGENT` into config, never read by the slice, and its absence makes the source record `source_unavailable` rather than hammering EDGAR anonymously.

**Blocked by:** 45

**Status:** ready-for-agent

**Configuration (hot-reloadable):**

- `seeds.sources` += `"formd"` to enable
- `seeds.formd_lookback_days = 30` — filing window
- `seeds.formd_max_per_cycle = 100` — filings considered per cycle (resolution attempts included)
- `seeds.formd_min_raise_usd = 0` — ignore raises below this; concentration is an operator choice
- `seeds.formd_tlds = ["com", "io", "ai", "tech", "co"]` — candidate domain suffixes tried during resolution
- `seeds.formd_base_url` — defaults to EDGAR, fixture-pointable in tests

**Architecture notes:** EDGAR is a new external system owned solely by this slice. Rate limits are real (SEC fair access: declared UA, modest QPS) — one bounded query per cycle, results through the kernel intel cache per the information-sourcing rules so repeated cycles within the TTL don't re-query. Name→domain resolution that fails validation is a data point (`seed.unresolved` event with the issuer name), not an error.

- [ ] Loopback EDGAR fixture: filings → validated domains registered with provenance to the filing index URL; unresolved names emit `seed.unresolved`, register nothing
- [ ] Missing User-Agent config yields `source_unavailable` events and zero queries
- [ ] Raise floor and TLD list hot-reload from `[seeds]` config; schema test covers the new keys
- [ ] Gate (lint, module-size, contract, tests) passes
