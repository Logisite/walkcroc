# 60: ATS intel slice (Greenhouse/Lever team probe)

**What to build:** New driver-level slice `slices/ats_intel` (`collect(ctx)` + `quanta`). For each seed domain slug, probe public no-key boards (Greenhouse boards-api, Lever postings) and tag the domain node with `ats_provider`, `ats_jobs_count`, `ats_departments`. Posting live is a bonus signal, never a gate; no board found = props absent, domain kept. Registered in `slices/registry.py`; emitted when spec behaviour `intel_ats` is true. Verified live via API/CLI, no new test files.

**Blocked by:** 58

**Status:** done

- [x] Slice runs under an `internship` spec with `intel_ats = true` and appears in watch quanta
- [x] Boards found are readable via API/CLI; missing boards do not fail the cycle
- [x] Failures logged per domain with lane/attempt, never raised out of collect

Composability: this slice runs inside any spec that enables its behaviour (including a plain `hunt`), not only under `kind = "internship"`. One walk can harvest, tag stage, probe ATS, and re-rank on the way.
