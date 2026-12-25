# 48: Seed source — public job boards (Greenhouse, Lever, Ashby)

**What to build:** Add `slices/seed_discovery/job_boards.py`: driven adapters over the three public, keyless job-board APIs (Greenhouse Boards, Lever Postings, Ashby Job Board). Active hiring is both a discovery signal and a qualification signal — a live board with recent postings means an operating company.

v1 shape, honestly scoped: boards are addressed by slug, so the candidate slug list is operator-configurable config (`seeds.job_board_slugs`), seeded initially from domains/companies already in the graph (frontier domains → guessed slugs) and from the operator's list. For each slug the adapter reads the board metadata/postings, extracts the company website domain, and funnels it through the shared `register.py` pipeline (denylist, dedupe, validation, `discovered_via` edge citing the board URL).

**Blocked by:** 45

**Status:** ready-for-agent

**Configuration (hot-reloadable):**

- `seeds.sources` += `"job_boards"` to enable
- `seeds.job_board_slugs = []` — operator-curated slugs, `board:slug` entries (e.g. `greenhouse:acme`, `lever:acme`, `ashby:acme`); empty means derive-from-graph mode
- `seeds.job_boards_derive_from_graph = true` — also try slugs derived from frontier-registered domain names
- `seeds.job_board_max_per_cycle = 50` — boards probed per cycle
- Per-board base URLs default to the public APIs and are fixture-pointable in tests

**Architecture notes:** three external systems, one submodule file with three small client functions (split into a `job_boards/` subpackage if it passes 400 lines). No other slice queries these APIs. A board that 404s is a recorded attempt failure, not a cycle failure; a board with no recent postings yields no candidates (staleness filter: newest posting within the configured window).

- [ ] Loopback board fixtures for at least two of the three APIs: live board → website domain registered with provenance; dead/stale board → no candidates, attempt recorded
- [ ] Slug derivation from graph domains respects the per-cycle probe cap and denylist
- [ ] Config schema accepts `[seeds]` job-board keys; hot-reload applies slug/cap changes without restart
- [ ] Gate (lint, module-size, contract, tests) passes
