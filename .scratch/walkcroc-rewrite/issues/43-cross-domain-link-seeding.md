# 43: Cross-domain link seeding, fully configurable and default-on, backwards compatible

**What to build:** The frontier only grows from outside today: spec domains and intel deposits. HTTP link-following is same-host only, so a crawled page's links to other companies are discarded even when they are the best discovery signal we have. Add bounded cross-domain seeding to the http walk: during page handling, external links that survive policy register their registrable domain as a new `pending` frontier seed, with a `links_to` graph edge from the source domain carrying the page URL as provenance, and a `seed.discovered` event. Once pending, existing machinery takes over untouched: scheduler prioritisation, DNS/registry/HN intel quanta, robots and pacing. The behaviour lives in `slices/http_walk/seeds.py` beside sitemap/Common-Crawl discovery (no new slice, no registry change), and every limit is a config knob so an operator can tune or disable it without code changes.

**Blocked by:** none

**Status:** ready-for-agent

**Configuration (all units, all hot-reloadable, defaults shown):**

- `crawl.link_seeding = true` — master switch; backwards compatible (old configs gain it by default), set false to opt out
- `crawl.link_seed_max_per_page = 10` — new domains seeded from one page
- `crawl.link_seed_max_per_cycle = 200` — new domains seeded per cycle, tracked in cycle metrics
- `crawl.link_seed_denylist = [...]` — registrable domains never seeded (platforms, CDNs, social, analytics); operator-editable, shipped with sane defaults
- Seeding only considers links whose path matches the existing priority pattern, keeping discovery focused on company-relevant pages rather than every outbound footer link

**Architecture notes:**

- Registration goes through the frontier (`register_domains`); the graph `links_to` edge is the provenance record and feeds scheduler prioritisation (degree/PageRank) so seeded domains compete fairly for iteration slots
- Deny-list matching is by registrable domain; subdomains of denied hosts are denied with them
- Cross-domain *page* following does not change: seeded domains are crawled in later cycles through the normal pending selector, never mid-page
- Anchor text is not carried by extraction today; if v1 needs it, that is an extractor change and belongs in this ticket's discussion, not a drive-by

- [ ] With `link_seeding = false`, crawl behaviour is unchanged and existing tests pass
- [ ] Loopback two-host fixture: a page linking to domain B registers B as pending with a `links_to` edge whose source is the linking page; denylisted hosts are ignored
- [ ] Per-page and per-cycle caps enforced and visible in metrics; caps hot-reload without restart
- [ ] `new_domains` in the today block reflects seeded domains; `seed.discovered` events carry source domain and page URL
- [ ] Config schema accepts the new crawl keys (unknown keys still rejected); gate (lint, module-size, contract, tests) passes
