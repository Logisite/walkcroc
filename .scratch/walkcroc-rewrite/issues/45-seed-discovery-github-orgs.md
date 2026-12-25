# 45: Seed discovery slice skeleton + GitHub organisations source

**What to build:** A new vertical slice, `slices/seed_discovery/`, that owns one behaviour: registering new candidate domains from external pools. This ticket lands the cell plus its first source, GitHub organisations; tickets 46–50 add one source submodule each without further registry/bootstrap changes.

- `slices/seed_discovery/__init__.py` — slice contract surface: `collect(ctx)` returning counts only, `quanta(ctx)` yielding one quantum per enabled source. Never raises; per-source failures are recorded per attempt and other sources continue.
- `slices/seed_discovery/register.py` — shared registration pipeline every source funnels through: registrable-domain normalisation and denylist matching via `kernel/scheduling/domains.py` (ticket 44), `frontier.known_domain` dedupe, optional validation, `register_domains`, a `discovered_via` graph edge with the source record URL as provenance, and a `seed.discovered` event (`{domain, via, source}`) in `out_dir/events.jsonl`.
- `slices/seed_discovery/github_orgs.py` — driven adapter for the GitHub Search API: organisations created within the configured window, low follower counts, homepage present. Uses the existing `github_api_url` config as base URL so tests point it at a loopback fixture. This slice owns GitHub *search*; clone_mine keeps owning cloning (documented carve-out, metadata only here).
- Wiring, exactly the sanctioned touches: one registry line in `slices/registry.py` (`"seeds"`, flag `intel_seeds`), intel pieces in `bootstrap/pieces.py` gated by spec behaviour `intel_seeds`, behaviour key in `daemon/specs.py`.

**Configuration (all hot-reloadable; defaults shown):**

- `seeds.sources = ["github_orgs"]` — enabled source submodules, operator-editable list, no code change to toggle a source
- `seeds.max_per_source_per_cycle = 100` — candidate budget per source per cycle
- `seeds.validate = true` — HTTP/MX validation before registration (kernel fetcher via `ctx`)
- `seeds.github_created_days = 30`, `seeds.github_max_followers = 500` — search window shaping
- Optional GitHub token arrives via bootstrap env injection (`WALKCROC_GITHUB_TOKEN` → config field), never read from env inside the slice and never required

**Blocked by:** 44

**Status:** ready-for-agent

- [ ] Slice registered and gated: `intel_seeds` off (default in cycle mode via flag) emits no quanta; on, one quantum per enabled source
- [ ] Loopback GitHub-search fixture: orgs with homepages register as pending with `discovered_via` edges and events; caps, denylist and dedupe enforced
- [ ] Per-source failure (API down) records the attempt and does not stop other sources or the cycle
- [ ] Config schema accepts `[seeds]` keys (unknown keys still rejected); README lists the new behaviour
- [ ] Gate (lint, module-size, contract, tests) passes; module sizes leave room for the ticket 46–50 submodules
