# 36: Instance lock survives a kill -9 through forked browser workers

**What to build:** After the daemon is killed with SIGKILL, its already-forked browser workers still hold the inherited `daemon.lock` file descriptor, so a restarted daemon reads the stale pid, refuses with `instance_locked`, and never serves. Commit d6da5f1 ("daemon: keep the instance lock out of forked children") closes the fd only for children spawned after `fleet.set_close_fds`, but the initial workers are forked by `fleet.start()` before that call. Close the lock fd at fork time in the child (for example `os.register_at_fork(after_in_child=...)` in `InstanceLock`, or pass the lock fd before the fleet starts) and keep the existing respawn path working. The drill `test_kill9_daemon_restart_steals_lock_and_serves` is the regression test; it fails on HEAD.

**Blocked by:** none

**Status:** ready-for-agent

- [ ] Restarted daemon after kill -9 acquires the lock and serves `/api/health`
- [ ] No forked child holds the lock fd (verified by scanning `/proc/*/fd` after the kill)
- [ ] Drill passes on a clean tree and the daemon logs its refusal reason instead of dying silently
