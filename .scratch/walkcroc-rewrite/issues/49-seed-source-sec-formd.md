# 49: Seed source — SEC Form D filings

**Measured before writing:** `GET https://www.sec.gov/Archives/edgar/daily-index/.../form.YYYYMMDD.idx` returned **403**; the keyless full-text endpoint `GET https://efts.sec.gov/LATEST/search-index?q=%22Form%20D%22&forms=D` returned **5,313 hits** with `display_names` (issuer name + CIK), `file_date`, `adsh`, `ciks`, `biz_states` — no domain field. So EDGAR EFTS is the endpoint, and name→domain resolution remains the whole problem.

**What to build:** Add `slices/seed_discovery/formd.py`: a driven adapter over SEC EDGAR Form D filings (every US private raise is public). This is the highest-quality signal of the six sources — real money raised — and the hardest matching problem: filings name companies, not domains.

Flow: query EDGAR EFTS Form D full-text endpoint for the lookback window (bounded date range, capped pages), take `display_names` issuer names, then resolve name → domain by candidate generation (slugified name over configured TLDs) with **mandatory validation**: a candidate registers only when it resolves, serves HTTP 200, and passes the shared pipeline. Unresolved names are recorded as events, never guessed into the frontier. EDGAR requires a declared User-Agent; it is injected by bootstrap from `WALKCROC_SEC_USER_AGENT` into config, never read by the slice, and its absence makes the source record `source_unavailable` rather than hammering EDGAR anonymously.

**Blocked by:** 45

**Status:** ready-for-agent

**Configuration (hot-reloadable):**

- `seeds.sources` += `"formd"` to enable
- `seeds.formd_lookback_days = 30` — filing window
- `seeds.formd_max_per_cycle = 100` — filings considered per cycle (resolution attempts included)
- `seeds.formd_min_raise_usd = 0` — ignore raises below this; concentration is an operator choice
- `seeds.formd_tlds = ["com", "io", "ai", "tech", "co"]` — candidate domain suffixes tried during resolution
- `seeds.formd_base_url` — defaults to `https://efts.sec.gov/LATEST/search-index`, fixture-pointable in tests; header UA from bootstrap-injected `WALKCROC_SEC_USER_AGENT`

**Architecture notes:** EDGAR is a new external system owned solely by this slice. Rate limits are real (SEC fair access: declared UA, modest QPS) — one bounded query per cycle, results through the kernel intel cache per the information-sourcing rules so repeated cycles within the TTL don't re-query. Name→domain resolution that fails validation is a data point (`seed.unresolved` event with the issuer name), not an error.


**Provenance and full stats (required in every source):**

`register.register_candidates` writes, for each newly registered domain:
- `frontier.domains` row (`pending`), plus a `domain` node in the graph
- `discovered_via` edge: `new_domain ← (source=<record URL>, ts)` — no edge for duplicates
- `seed.discovered` event in `events.jsonl`: `{ts, event, domain, via, source, source_domain?, considered, accepted, rejected: {denylisted, known, hosted, invalid, validation_failed, cap}}`
- per-source cycle stats in `ctx.metrics["seed_sources"][via]`: `considered`, `accepted`, `rejected` by reason, `errors`, `duration_s`, `last_error`

`GET /api/watch` and `walkcroc stats` therefore show, per source: how many candidates were considered, accepted, and why the rest were rejected, plus the provenance URL of every registration through `discovered_via`. No raw SQL needed. Source-specific provenance fields are listed below.

Replacement research: EDGAR daily `.idx` 403; **EFTS** `https://efts.sec.gov/LATEST/search-index?q=%22Form%20D%22&forms=D` works keylessly with declared UA (5,313 hits; 138 distinct issuer names in first 100, mostly funds/LLCs). Add `formd_exclude_fund_words` config (fund, partners, capital, holdings, llc, l.p., trust, arbitrage) to cut junk before name→domain resolution; EFTS returns `display_names` + `ciks`, no domain, so candidate TLD guesses + mandatory HTTP/MX validation remain required. Provenance: `via = "formd"`, `source = https://www.sec.gov/Archives/edgar/data/<cik>/<adsh>/`, `source_domain = issuer display_name`.

- [ ] Loopback EDGAR fixture: filings → validated domains registered with provenance to the filing index URL; unresolved names emit `seed.unresolved`, register nothing
- [ ] Missing User-Agent config yields `source_unavailable` events and zero queries
- [ ] Raise floor and TLD list hot-reload from `[seeds]` config; schema test covers the new keys
- [ ] Gate (lint, module-size, contract, tests) passes
