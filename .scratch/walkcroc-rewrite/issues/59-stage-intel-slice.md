# 59: Stage intel slice (SEC Form D tagging)

**What to build:** New driver-level slice `slices/stage_intel` (`collect(ctx)` + `quanta`). For each seed domain, query SEC EDGAR EFTS (`forms=D`, q=domain root slug), and tag the domain node in the graph with funding signal props (`formd_hits`, `formd_names`, `funding_signal`, source URL) via `upsert_node` merge. Registered in `slices/registry.py`; emitted by `bootstrap/pieces.py` intel pieces when spec behaviour `intel_stage` is true. Failures logged per domain, never raised. Verified live via API/CLI, no new test files.

**Blocked by:** 58

**Status:** done

- [x] Slice runs under an `internship` spec with `intel_stage = true` and appears in watch quanta
- [x] Domain nodes gain funding props readable via API/CLI provenance/stats
- [x] Missing EDGAR user-agent or HTTP failure logs a structured failure, cycle continues

Composability: this slice runs inside any spec that enables its behaviour (including a plain `hunt`), not only under `kind = "internship"`. One walk can harvest, tag stage, probe ATS, and re-rank on the way.
