# 45: Seed discovery slice skeleton + GitHub recent-repositories source

**What to build:** A new vertical slice, `slices/seed_discovery/`, that owns one behaviour: registering new candidate domains from external pools. This ticket lands the cell plus its first source, GitHub organisations; tickets 46–50 add one source submodule each without further registry/bootstrap changes.

- `slices/seed_discovery/__init__.py` — slice contract surface: `collect(ctx)` returning counts only, `quanta(ctx)` yielding one quantum per enabled source. Never raises; per-source failures are recorded per attempt and other sources continue.
- `slices/seed_discovery/register.py` — shared registration pipeline every source funnels through: registrable-domain normalisation and denylist matching via `kernel/scheduling/domains.py` (ticket 44), `frontier.known_domain` dedupe, optional validation, `register_domains`, a `discovered_via` graph edge with the source record URL as provenance, and a `seed.discovered` event (`{domain, via, source}`) in `out_dir/events.jsonl`.
- `slices/seed_discovery/github_repos.py` — driven adapter for GitHub repository search. **Measured before writing:** `GET /search/users?q=type:org created:>=...` returns 12,542 orgs/day but 0/10 sampled org profiles had `blog` (homepage), so org search yields ~0 domains. `GET /search/repositories?q=created:>DATE&sort=created&order=desc&per_page=100` returns ~1.87M recent repos, 67/100 with `homepage`, and **16 unique non-hosted registrable domains per 100 repos** after dropping GitHub Pages/Vercel/Netlify/etc. That is the actual source: seed domains from repo `homepage`, not org profiles. Uses existing `github_api_url` as base URL so tests point at a loopback fixture. This slice owns GitHub *search*; clone_mine keeps cloning (documented carve-out, metadata only here).

**Hosted-platform homepage filter (measured):** the 67 homepages included many `*.github.io`, `pages.dev`, `vercel.app`, `netlify.app`, `buymeacoffee.com`, `x.com`, `youtu.be`. Those must join the seed denylist before counting yield, or ~75% of candidates are junk.
- Wiring, exactly the sanctioned touches: one registry line in `slices/registry.py` (`"seeds"`, flag `intel_seeds`), intel pieces in `bootstrap/pieces.py` gated by spec behaviour `intel_seeds`, behaviour key in `daemon/specs.py`.

**Configuration (all hot-reloadable; defaults shown):**

- `seeds.sources = ["github_repos"]` — enabled source submodules, operator-editable list, no code change to toggle a source
- `seeds.max_per_source_per_cycle = 100` — candidate budget per source per cycle
- `seeds.validate = true` — HTTP/MX validation before registration (kernel fetcher via `ctx`)
- `seeds.github_created_days = 1` — repository creation window
- `seeds.github_max_pages_per_cycle = 3` — search pages (100 repos each) per cycle; 3 pages ≈ 48 candidate domains/cycle at the measured rate
- Optional GitHub token arrives via bootstrap env injection (`WALKCROC_GITHUB_TOKEN` → config field), never read from env inside the slice and never required

**Blocked by:** 44

**Status:** done


**Provenance and full stats (required in every source):**

`register.register_candidates` writes, for each newly registered domain:
- `frontier.domains` row (`pending`), plus a `domain` node in the graph
- `discovered_via` edge: `new_domain ← (source=<record URL>, ts)` — no edge for duplicates
- `seed.discovered` event in `events.jsonl`: `{ts, event, domain, via, source, source_domain?, considered, accepted, rejected: {denylisted, known, hosted, invalid, validation_failed, cap}}`
- per-source cycle stats in `ctx.metrics["seed_sources"][via]`: `considered`, `accepted`, `rejected` by reason, `errors`, `duration_s`, `last_error`

`GET /api/watch` and `walkcroc stats` therefore show, per source: how many candidates were considered, accepted, and why the rest were rejected, plus the provenance URL of every registration through `discovered_via`. No raw SQL needed. Source-specific provenance fields are listed below.

Provenance: `via = "github_repos"`, `source = https://api.github.com/search/repositories?q=...`, `source_domain = <repository homepage URL>` on the event. Measured yield: 3 pages → 21 unique non-hosted domains, **7 org-owned**; filter `owner.type == Organization` by default (`github_org_owners_only = true`) to avoid personal projects, ~7/cycle at cap 3 pages.

- [x] Slice registered and gated: `intel_seeds` off (default in cycle mode via flag) emits no quanta; on, one quantum per enabled source
- [x] Loopback GitHub-search fixture: repos with homepages register as pending with `discovered_via` edges and events; hosted-platform denylist, caps and dedupe enforced
- [x] Per-source failure (API down) records the attempt and does not stop other sources or the cycle
- [x] Config schema accepts `[seeds]` keys (unknown keys still rejected); README lists the new behaviour
- [x] Gate (lint, module-size, contract, tests) passes; module sizes leave room for the ticket 46–50 submodules


**Implemented:** `seed_discovery` slice with `register.register_candidates`
(provenance `discovered_via` edge, `seed.discovered` event with
considered/accepted/rejected breakdown, per-source `seed_sources` metrics)
and `github_repos` adapter. Measured live: GitHub org profiles yielded
0/10 homepages, so the source uses recent repository homepages filtered
to `owner.type == Organization` and hosted-platform denylists, yielding
~7 org-owned domains per 3 search pages. `github_org_owners_only` and all
caps are configurable and hot-reloadable.
