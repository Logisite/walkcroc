# 04: Small intel slices: registries, HN, graphwalk

**What to build:** The three small collector behaviours migrated behind the registry contract: package registry deposits (npm and PyPI maintainers, seed-scoped), Hacker News comment deposits with author accounts, and graph expansion writing hints back as frontier seeds. Each keeps its current internal logic; only its wiring moves.

**Blocked by:** 03 (registry, bootstrap, ctx proven by the pilot).

**Status:** done

- [x] Registry slice deposits match deployed behaviour on fixture registry data
- [x] HN slice deposits match deployed behaviour on fixture HN data
- [x] Graphwalk hints land as queued frontier seeds, no direct orchestrator calls remain for these three
- [x] Acceptance harness green for all three legs
