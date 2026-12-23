# 31: Time-window stats in watch/API ("how many today?")

**What to build:** `watch` and `/api/stats` gain a today block: pages visited today, new email nodes today by kind (personal / personal_freemail / third_party / generic-rejected counted separately where recorded), new domains today, uniques, today's per-hour breakdown, and a trailing 7-day per-day table (pages / hits / personal hits), so uptime gaps and daily yield are visible at a glance. Operator questions like "how many did the VM find today?" must be answerable from the API alone; scanning result files on the host is the raw-SQLite smell ticket 27 removed for graph questions. Windows are calendar day in the daemon's configured timezone (default UTC), computed from frontier `fetched_at` and graph `first_seen` at query time (bounded indexed scans, no stored counters to drift).

**Blocked by:** 27, 28

**Status:** ready-for-agent

- [ ] `/api/watch` and `/api/stats` include a `today` block (pages, new emails by kind, new domains)
- [ ] `walkcroc stats` renders the today block; `walkcroc watch` shows today's finds prominently
- [ ] Test asserts today counts against a seeded temp graph/frontier with backdated rows excluded
- [ ] Watch renders uptime, today's per-hour rows, and the 7-day table
- [ ] No raw result-file or database reads needed to answer daily-find questions
