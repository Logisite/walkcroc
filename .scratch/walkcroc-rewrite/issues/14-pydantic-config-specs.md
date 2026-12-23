# 14: Pydantic config and spec schemas

**What to build:** Replace the hand-written TOML validators for the daemon config and desired-state specs with declarative Pydantic models. Files on disk do not change; validation outcomes do not change: unknown keys rejected, wrong types and out-of-range values refused, restart-required fields (daemon host/port/mode) classified and reported, invalid reloads keep last-good values with structured events, watcher debounce unchanged. Error messages become structured validation reports fed into the existing reload-failure events.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] Config and spec validation is expressed as declarative models; hand-rolled kind/range checking code is deleted
- [x] Invalid config or spec files keep last-good running state, emit the same structured reload-failed events, and never partially apply
- [x] Restart-required classification and config version counter behave exactly as before, including mode enum validation
- [x] Watcher and reconciler suites green; generated example config from init still validates
