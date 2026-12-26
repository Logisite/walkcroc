# 47: Seed source — Product Hunt launches

**Measured before writing:** the keyless Product Hunt Atom feed (`/feed`) returns 50 entries but **zero external hrefs** (only `producthunt.com/products/<slug>` links), and fetching a product page also yielded zero external hrefs without JS. So the Atom feed cannot supply domains. The GraphQL API requires a token. `seeds.sources += "product_hunt"` stays disabled by default in `seeds.sources` until a token is configured; with a token, one bounded GraphQL query per cycle returns launch `website` URLs directly.

**What to build:** Add `slices/seed_discovery/product_hunt.py`: a driven adapter over the Product Hunt GraphQL API (`launchOrder: VOTES|NEWEST`, `first: <=50`) returning recent launches' `website` fields, fed through the shared `register.py` pipeline (denylist, dedupe, optional validation, `discovered_via` edge citing the launch URL, `seed.discovered` event).

Product Hunt is a daily drip of small, hungry startups — low volume, high fit. The API needs a developer token: it is injected by bootstrap from `WALKCROC_PRODUCT_HUNT_TOKEN` into config (never read inside the slice, never required at startup — without a token the source records one structured `source_unavailable` event per cycle and yields nothing, so a missing token is a visible state, not a crash loop).

**Blocked by:** 45

**Status:** ready-for-agent

**Configuration (hot-reloadable):**

- `seeds.sources` += `"product_hunt"` to enable
- `seeds.product_hunt_max_per_cycle = 50` — launches considered per cycle
- `seeds.product_hunt_order = "votes"` — `votes` or `newest`; ordering is a config choice, not code
- `seeds.product_hunt_base_url` — defaults to the public GraphQL endpoint, fixture-pointable in tests

**Architecture notes:** Product Hunt is a new external system owned solely by this slice. Launches are fetched in one bounded query per cycle (no pagination walks), candidates validated through the shared pipeline, and launch-day freshness is the point — a daily query, not a backfill.


**Provenance and full stats (required in every source):**

`register.register_candidates` writes, for each newly registered domain:
- `frontier.domains` row (`pending`), plus a `domain` node in the graph
- `discovered_via` edge: `new_domain ← (source=<record URL>, ts)` — no edge for duplicates
- `seed.discovered` event in `events.jsonl`: `{ts, event, domain, via, source, source_domain?, considered, accepted, rejected: {denylisted, known, hosted, invalid, validation_failed, cap}}`
- per-source cycle stats in `ctx.metrics["seed_sources"][via]`: `considered`, `accepted`, `rejected` by reason, `errors`, `duration_s`, `last_error`

`GET /api/watch` and `walkcroc stats` therefore show, per source: how many candidates were considered, accepted, and why the rest were rejected, plus the provenance URL of every registration through `discovered_via`. No raw SQL needed. Source-specific provenance fields are listed below.

Replacement research: Atom feed has zero external hrefs; browser (Camoucat) hits Cloudflare 403 "Just a moment..." on both `/` and `/products/<slug>`; `www.producthunt.com/frontend/graphql` also 403. Therefore **official API v2 GraphQL** (`api.producthunt.com/v2/api/graphql`, `posts { edges { node { name website votesCount createdAt url } } }`) with `WALKCROC_PRODUCT_HUNT_TOKEN` (free developer_token) is the only working path; tokenless mode records `source_unavailable` and yields 0. Provenance: `via = "product_hunt"`, `source = post.url`, `source_domain = post.website`.

- [ ] Loopback GraphQL fixture: launches become pending domains with provenance to the launch URL; tokenless operation records `source_unavailable`, not errors; Atom feed is explicitly NOT used as a fallback (measured zero external links)
- [ ] Duplicate domains across launches/days dedupe via `known_domain` before registration
- [ ] Caps and ordering hot-reload from `[seeds]` config; schema test covers the new keys
- [ ] Gate (lint, module-size, contract, tests) passes
