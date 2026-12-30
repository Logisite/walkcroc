# 58: Declared run kinds in desired specs

**What to build:** A person can declare what kind of run will happen in the desired-spec TOML (`daemon/specs.py` `SpecSection.kind`). Today only `hunt|exhaust|drain|audit`. Add `internship`, `seed-forming`, `information-harvesting` as kinds, and `intel_stage` / `intel_ats` as behaviours in `BehavioursSection`, so the same daemon/graph serves different declared purposes per run. Verification is via the API/CLI itself (`walkcroc watch`, spec registry), no new test files.

**Blocked by:** none

**Status:** done

- [x] `kind = "internship"` spec parses and shows in watch/API spec list
- [x] Old specs (`kind = "hunt"`) unchanged and still parse
- [x] Unknown kind still rejected (extra=forbid discipline kept)

Composability: kinds do not gate slices -- behaviours do. A `hunt` spec with `intel_stage`/`intel_ats` true tags and re-ranks for internship inside the same run; `kind = "internship"` is only the declared intent/priority label. Operator writes one custom desired TOML combining behaviours freely.
