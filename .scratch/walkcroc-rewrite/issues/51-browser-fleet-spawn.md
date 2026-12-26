# 51: Replace forked browser workers with spawn to clear DeprecationWarning

**What to build:** `BrowserFleet` uses `mp.get_context("fork")` and forks workers out of the multithreaded daemon process. Python 3.14 emits `DeprecationWarning: This process is multi-threaded, use of fork() may lead to deadlocks in the child` on every worker spawn (138+ recycles observed under load). Upgrading to Python 3.15 will not remove the warning or the risk; the fix is a start method that does not inherit parent locks. Switch to `spawn` (or `forkserver`) and keep process-group registration, close-fd handling, `map_tasks` serialization, resize-down termination, and heartbeat recycling unchanged. Workers already launch browsers lazily via injected config in task tuples, so losing inherited state is low cost; the only added cost is re-importing modules per worker (~1.5 s, once per worker, not per task).

**Blocked by:** none

**Status:** ready-for-agent

- [ ] Fleet uses `spawn`; no `fork()` DeprecationWarning in the test or daemon logs
- [ ] Real-fleet tests pass: `map_tasks`, resize down/up, stuck-worker recycle, shutdown leaves no children
- [ ] `daemon` start-to-ready time regresses by under 2 s compared with fork (measured on a throwaway instance)
- [ ] Gate with `-W error::DeprecationWarning` on the fleet/daemon tests passes
