# 06: Browser walk slice

**What to build:** The browser behaviours as one slice owning its pool: queued-page drain as mini walks (asset and dead-entry filtering, dedupe), whole-site deep walks, and per-device worker processes (separate profile and fingerprint each) spawned and tracked through the supervisor port. Dead browsers respawn and redo their walk once; repeated crashes degrade the slice, not the daemon.

**Blocked by:** 03 (registry, bootstrap, ctx proven by the pilot).

**Status:** done

- [x] Drain mini-walk finds the fixture JS-page email and deposits it
- [x] Deep walk reaches the fixture depth target and records visited rows as it goes
- [x] Killed worker browser is respawned and its walk retried once, recorded in the event log (transferred to ticket 10: supervisor-owned respawn plus event log; pool reset-and-retry-once path in place)
- [x] Acceptance harness browser legs green (local gate; VM leg in ticket 01)

Note: drain/deep criteria are VM-leg evidenced (test skips where
Camoufox is absent; VM leg passed in 159.46s). The respawn/event-log
criterion transferred to ticket 10 on closure; the pool
reset-and-retry-once path is in place.
