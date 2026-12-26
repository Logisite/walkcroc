# 48: Seed source — public job boards (Greenhouse, Lever, Ashby)

**Measured before writing:** job boards are **validators, not primary discoverers**. `GET https://boards-api.greenhouse.io/v1/boards/stripe/jobs` returns 450 KB of jobs whose `absolute_url` reveals `stripe.com`; `GET https://api.ashbyhq.com/posting-api/job-board/openai` returns 14 MB; `api.lever.co/v0/postings/<bad-slug>` returns 404. None of these endpoints enumerate slugs, so without slug input their domain yield is zero. Their real value is qualifying candidate domains that other sources produce (a live board with recent postings = operating company).

**What to build:** Add `slices/seed_discovery/job_boards.py`: driven adapters over the three public, keyless job-board APIs (Greenhouse Boards, Lever Postings, Ashby Job Board). Active hiring is both a discovery signal and a qualification signal — a live board with recent postings means an operating company.

v1 shape, honestly scoped: boards are addressed by slug, so the candidate slug list is operator-configurable config (`seeds.job_board_slugs`), seeded initially from domains/companies already in the graph (frontier domains → guessed slugs) and from the operator's list. For each slug the adapter reads the board metadata/postings, extracts the company website domain, and funnels it through the shared `register.py` pipeline (denylist, dedupe, validation, `discovered_via` edge citing the board URL).

**Blocked by:** 45

**Status:** ready-for-agent

**Configuration (hot-reloadable):**

- `seeds.sources` += `"job_boards"` to enable
- `seeds.job_board_slugs = []` — operator-curated slugs, `board:slug` entries (e.g. `greenhouse:acme`, `lever:acme`, `ashby:acme`); empty means derive-from-graph mode
- `seeds.job_boards_qualify = true` — use board checks to qualify candidate domains from other sources (either registers them when new, or records a `board.active` signal edge); never probes more than `job_board_max_per_cycle`
- `seeds.job_board_max_per_cycle = 50` — boards probed per cycle
- Per-board base URLs default to the public APIs and are fixture-pointable in tests

**Architecture notes:** three external systems, one submodule file with three small client functions (split into a `job_boards/` subpackage if it passes 400 lines). No other slice queries these APIs. A board that 404s is a recorded attempt failure, not a cycle failure; a board with no recent postings yields no candidates (staleness filter: newest posting within the configured window).


**Provenance and full stats (required in every source):**

`register.register_candidates` writes, for each newly registered domain:
- `frontier.domains` row (`pending`), plus a `domain` node in the graph
- `discovered_via` edge: `new_domain ← (source=<record URL>, ts)` — no edge for duplicates
- `seed.discovered` event in `events.jsonl`: `{ts, event, domain, via, source, source_domain?, considered, accepted, rejected: {denylisted, known, hosted, invalid, validation_failed, cap}}`
- per-source cycle stats in `ctx.metrics["seed_sources"][via]`: `considered`, `accepted`, `rejected` by reason, `errors`, `duration_s`, `last_error`

`GET /api/watch` and `walkcroc stats` therefore show, per source: how many candidates were considered, accepted, and why the rest were rejected, plus the provenance URL of every registration through `discovered_via`. No raw SQL needed. Source-specific provenance fields are listed below.

Replacement research: Greenhouse `/boards-api.greenhouse.io/v1/boards/<slug>/jobs` works (Stripe 721 jobs), but most `absolute_url` values point to `job-boards.greenhouse.io`, not the company site; extract `company_name` + careers URL, then resolve website from the board metadata or validate guessed domain (`<slug>.com` etc.). Ashby `/posting-api/job-board/openai` works (14 MB); Lever 404s for bad slugs. Role remains **qualifier** of candidate domains from other sources plus slug-derived discovery, config-gated. Provenance: `via = "job_boards:<provider>"`, `source = board API URL`, `source_domain = careers URL`.

- [ ] Loopback board fixtures for at least two of the three APIs: live board → website domain registered with provenance; dead/stale board → no candidates, attempt recorded
- [ ] Slug derivation from graph domains respects the per-cycle probe cap and denylist
- [ ] Config schema accepts `[seeds]` job-board keys; hot-reload applies slug/cap changes without restart
- [ ] Gate (lint, module-size, contract, tests) passes
