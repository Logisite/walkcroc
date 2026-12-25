# 44: Split http_walk seeds by behaviour, move domain policy to kernel

**What to build:** `slices/http_walk/seeds.py` (236 lines) does three jobs: starting pages inside a known domain (homepage/sitemap/Common Crawl), sitemap parsing, and cross-domain link seeding (registrable domain, denylist, registration). Split it by behaviour into a package so each file has one job and grows independently:

- `kernel/scheduling/domains.py` (new) — shared domain policy: `registrable_domain(host)` and denylist matching, moved out of `seeds.py`. Both link seeding today and seed discovery (ticket 45+) call this one implementation; policy lives in kernel scheduling beside classification/prioritisation, where shared rules belong.
- `slices/http_walk/seeds/pages.py` — page seeds for known domains only: `base_candidates`, `parse_sitemap_text`, `discover_sitemap_urls`, Common Crawl page seeds, `seed_urls`.
- `slices/http_walk/seeds/links.py` — `seed_from_links` + `seed.discovered` event emission, importing registrable/denylist policy from kernel.
- `slices/http_walk/seeds/__init__.py` — public surface re-exporting `seed_urls`, `seed_from_links`, `base_candidates`, so `walk.py` imports do not change.

Pure refactor: no behaviour change, no config change. This is prerequisite structure for ticket 45, whose slice reuses the kernel policy instead of a second copy.

**Blocked by:** none

**Status:** ready-for-agent

- [ ] `kernel/scheduling/domains.py` owns registrable-domain and denylist matching; `seeds.py` no longer contains them
- [ ] `slices/http_walk/seeds/` package with `pages.py` and `links.py`, each under 400 lines with room to grow
- [ ] `walk.py` import surface unchanged via package re-exports; `test_link_seeds.py` imports registrable policy from kernel
- [ ] Existing http_walk and link-seed tests pass unmodified in behaviour; gate (lint, module-size, contract) passes
