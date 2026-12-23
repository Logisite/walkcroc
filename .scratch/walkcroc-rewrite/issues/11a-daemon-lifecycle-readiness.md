# 11a: Daemon lifecycle and readiness hardening

**What to build:** Split from ticket 11. Readiness probe separate from liveness (`/api/ready` checks DB write access and fleet state; `/api/health` only proves the process is up), full phase machine surfaced in health (`starting -> running -> draining -> stopping -> stopped`) with work rejected in wrong phases, single-flight cycle loop, second-signal force exit, stale `service.json` detection by pid plus process start time (pid-reuse safe), idempotent stop, bounded API concurrency with 503 shedding, HTTP socket timeouts, watcher debounce so half-written config never flickers, config version counter and restart-required list in health and watch.

**Blocked by:** 11 (migrator/canary/cutover core).

**Status:** done

- [x] `/api/health` is liveness only; `/api/ready` reports DB and fleet readiness with 503 when degraded
- [x] Phase machine enforced: stop is idempotent, work refused while draining/stopping, second signal force-exits
- [x] Stale registry entry (dead pid or pid-reuse mismatch) is not trusted by the client
- [x] API concurrency bounded with 503 shedding and socket timeouts; watcher debounces torn config writes
