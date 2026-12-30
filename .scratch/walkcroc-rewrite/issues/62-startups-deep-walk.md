# 62: One orchestrating TOML executes many run TOMLs in one daemon

**What to build:** Required end state, not a hack: one orchestrating TOML in one daemon declares and executes multiple run TOMLs concurrently -- e.g. an orchestrator spec naming production, the deep 2022-2024 startups walk, and the re-rank runtime. Today `run_specs` executes enabled specs sequentially in the cycle thread and no TOML can reference another; that sequential behaviour is the gap this ticket closes. The deep-walk run itself is `desired/startups-2022-2024.toml` (below), resumable via frontier checkpointing. It walks the already-fetched pending/partial startup domains at high depth (`max_depth`, `graph_expand_depth` raised), with `workers` cap above 10 for the non-browser HTTP walk (added to `CapsSection` so a spec can declare it) and browser kept to the single daemon queue (`browser = false` in the spec; the fleet/drainer is global). Behaviours: http, graphwalk, intel_seeds, intel_stage, intel_ats, intel_rerank -- finding more seeds and re-ranking them in the same run. Resume is the existing frontier checkpointing; no new state. Verified live via API/CLI, no new test files.

**Blocked by:** 58, 59, 60, 61

**Status:** done

- [x] One orchestrating TOML names multiple run specs and the single daemon executes them concurrently (each on its own walk thread; browser stays on the one drainer queue)
- [x] TOML parses (`workers` cap accepted) and the spec appears in watch alongside production
- [x] HTTP walk runs with the declared worker cap; browser work stays on the one daemon drainer queue
- [x] Kill/restart mid-walk resumes from frontier checkpoint without redoing finished domains
- [x] New seeds found by the deep walk are stage/ATS-tagged and re-ranked in the same run

Correction: the spec formerly named startups-2022-2024 claimed a founding-year cohort that no code implements; it only ever selected pending/partial domains. Renamed to startups-deep-walk (honest mechanism); the real date-filtered cohort is ticket 64.
