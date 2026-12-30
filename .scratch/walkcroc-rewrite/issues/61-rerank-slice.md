# 61: Re-rank worker thread: dedicated runtime over the already-found graph

**What to build:** Required end state, not a hack: a dedicated daemon-owned worker THREAD (like `BrowserDrainer`, registered with the supervisor, dies cleanly on stop) running the re-rank runtime for this one requirement. It executes `slices/rerank_intel` (`collect`/`quanta`, lane `rerank`) in its own loop, independent of the crawl cycle thread. The slice scores each seed domain from props already in the single graph DB (`formd_hits`, `funding_signal`, `ats_jobs_count`, `ats_departments`) via cheap per-node `resolve()` -- no full-graph scans, no new nodes or edges. Writes overwrite-only bounded props (`rerank_score`, `rerank_band`, `rerank_at`) so re-runs cannot balloon the DB or slow parsing; node and props-key counts stay constant. Registered in `slices/registry.py`, emitted by intel pieces when spec behaviour `intel_rerank` is true. Watch/stats panels surface it as the `rerank` quantum. Verified live via API/CLI, no new test files.

**Blocked by:** 59, 60

**Status:** done

- [x] A dedicated daemon re-rank thread exists (supervisor-registered role), runs independently of the cycle thread, and stops cleanly with the daemon
- [x] `rerank` quanta appear in watch under a spec with `intel_rerank = true`
- [x] Domain nodes gain only `rerank_*` props, same keys overwritten each run (DB size does not grow per run)
- [x] Score uses only existing stage/ATS props; domains without them score 0 and stay in the graph
