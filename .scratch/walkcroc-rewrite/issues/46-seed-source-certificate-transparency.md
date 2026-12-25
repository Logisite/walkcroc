# 46: Seed source — certificate transparency (crt.sh)

**What to build:** Add `slices/seed_discovery/crtsh.py`: a driven adapter over certificate-transparency logs via crt.sh's JSON API, yielding candidate registrable domains from recently issued certificates. New domains appear here at first-cert issuance, often before any launch announcement — the freshest signal of the six sources, and the noisiest, so validation is mandatory for this source.

Flow: query crt.sh for the configured TLD endings within the lookback window (base URL configurable for tests), extract SAN/common names, reduce to registrable domains with `kernel/scheduling/domains.py`, drop known/denylisted, then the shared `register.py` pipeline with validation **required before registration** (MX present + HTTP 200 via the kernel fetcher), because raw CT volume is mostly subdomains of existing domains and DV-spam.

**Blocked by:** 45

**Status:** ready-for-agent

**Configuration (hot-reloadable):**

- `seeds.sources` += `"crtsh"` to enable (no fold-out without it)
- `seeds.crtsh_tlds = ["io", "dev", "ai", "tech", "app", "co", "com"]` — the endings worth mining
- `seeds.crtsh_lookback_hours = 24` — query window
- `seeds.crtsh_max_per_cycle = 200` — candidates considered per cycle (validation rejects do not consume registration budget, do consume query budget)
- `seeds.crtsh_base_url` — defaults to crt.sh, points at fixture servers in tests

**Architecture notes:** CT logs are public DNS-adjacent infrastructure; this source lives in seed_discovery (it registers domains), not dns_intel (which enriches known domains) — no shared external system, no boundary conflict. Failures (crt.sh 5xx, timeouts) follow the slice contract: recorded per attempt, source marked degraded for the cycle, other sources continue.

- [ ] Loopback crt.sh fixture: certificate names become validated pending domains with `discovered_via` edges citing the crt.sh query URL
- [ ] Denylisted, known and subdomain-only candidates never register; validation failures are counted, not raised
- [ ] Caps and TLD list hot-reload from `[seeds]` config; schema test covers the new keys
- [ ] Gate (lint, module-size, contract, tests) passes
