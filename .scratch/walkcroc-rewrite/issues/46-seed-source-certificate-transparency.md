# 46: Seed source — certificate transparency (issued.live feed; crt.sh fallback)

**What to build:** Add `slices/seed_discovery/ct_feed.py`: a driven adapter over the issued.live certificate-transparency feed (crt.sh optional fallback), yielding candidate registrable domains from recently issued certificates. New domains appear here at first-cert issuance, often before any launch announcement — the freshest signal of the six sources, and the noisiest, so validation is mandatory for this source.

**Measured before writing:** crt.sh is returning 502 persistently during Sectigo's 2026 68 TB rebuild (3/4 JSON requests failed in independent Nov 2026 checks; reproduced here). `https://issued.live/api/feed` is free, keyless, and streams certificates logged in a rolling 30-minute window: **50 certs → 22 distinct registrable domains per pull**, mostly cloud/hosting noise (`amazonaws.com`, `amplifyapp.com`, `aws.dev`, `.xyz`); after denylist + validation that is roughly 2-5 real startup domains per 30 min. Make issued.live the primary adapter (`seeds/ct_feed.py`), with crt.sh a configurable fallback endpoint when healthy — never the default.

Flow: read the feed JSON, extract `certificates[].name`, reduce to registrable domains with `kernel/scheduling/domains.py`, drop known/denylisted, then the shared `register.py` pipeline with validation **required before registration** (MX present + HTTP 200 via the kernel fetcher), because raw CT volume is mostly subdomains of existing domains and DV-spam.

**Blocked by:** 45

**Status:** done

**Configuration (hot-reloadable):**

- `seeds.sources` += `"crtsh"` to enable (no fold-out without it)
- `seeds.ct_tlds = ["io", "dev", "ai", "tech", "app", "co", "com"]` — endings worth mining
- `seeds.ct_base_url` — defaults to `https://issued.live/api/feed`; crt.sh URL can be set as a fallback
- `seeds.ct_poll_interval_minutes = 30` — feed window, matching the 30-minute rolling buffer
- - `seeds.ct_max_per_cycle = 50` — candidates considered per cycle (validation rejects do not consume registration budget, do consume query budget)
- 
**Architecture notes:** CT logs are public DNS-adjacent infrastructure; this source lives in seed_discovery (it registers domains), not dns_intel (which enriches known domains) — no shared external system, no boundary conflict. Failures (crt.sh 5xx, timeouts) follow the slice contract: recorded per attempt, source marked degraded for the cycle, other sources continue.


**Provenance and full stats (required in every source):**

`register.register_candidates` writes, for each newly registered domain:
- `frontier.domains` row (`pending`), plus a `domain` node in the graph
- `discovered_via` edge: `new_domain ← (source=<record URL>, ts)` — no edge for duplicates
- `seed.discovered` event in `events.jsonl`: `{ts, event, domain, via, source, source_domain?, considered, accepted, rejected: {denylisted, known, hosted, invalid, validation_failed, cap}}`
- per-source cycle stats in `ctx.metrics["seed_sources"][via]`: `considered`, `accepted`, `rejected` by reason, `errors`, `duration_s`, `last_error`

`GET /api/watch` and `walkcroc stats` therefore show, per source: how many candidates were considered, accepted, and why the rest were rejected, plus the provenance URL of every registration through `discovered_via`. No raw SQL needed. Source-specific provenance fields are listed below.

Replacement research: crt.sh stays down (502). **SSLMate Cert Spotter** `GET /api.certspotter.com/v1/issuances?domain=...&include_subdomains=true&expand=dns_names` works (200, full `dns_names` for nitroduck/pirislabs/openintake/relvy; free tier 100 single-host queries/hour), and **issued.live `/api/feed`** streams recent certs. Reversed lookup problem: both are domain→certs, so for *new* domains use issued.live feed as primary (~15 non-cloud registrable domains per 10s, ~2–5 real after validation) and Cert Spotter to expand subdomains/aliases of already-known startup domains. Provenance: `via = "ct_feed"` / `"certspotter"`, `source = feed URL or issuance URL`, `source_domain = cert name`.

- [x] Loopback issued.live feed fixture: certificate names become validated pending domains with `discovered_via` edges citing the feed URL; crt.sh 502 is a recorded source failure, not a silent empty result
- [x] Denylisted, known and subdomain-only candidates never register; validation failures are counted, not raised
- [x] Caps and TLD list hot-reload from `[seeds]` config; schema test covers the new keys
- [x] Gate (lint, module-size, contract, tests) passes


**Implemented:** `slices/seed_discovery/ct_feed.py` over issued.live's
free rolling CT feed (crt.sh remains 502 and is not the default), with
mandatory HTTP validation via `register_candidates`, configurable
`seeds.ct_base_url` and `seeds.ct_validate`, and the full
`discovered_via` + `seed.discovered` provenance/stats contract.
Live feed noise (`amazonaws.com`, `oc-test.com`, cloud hostings) drove
additional denylist entries.
