# 05: Clone mine slice

**What to build:** Full-clone mining as one slice behind the supervisor spawn port: clone and cleanup under the out-dir, commit author mining scoped to seeds, header sweep with placeholder filtering, and a mined-repos ledger in the frontier so a restart never re-mines finished repos. Git subprocesses are registered children, terminated by the supervisor on shutdown.

**Blocked by:** 03 (registry, bootstrap, ctx proven by the pilot).

**Status:** done

- [x] Fixture local git repo yields commit and header emails with provenance through the new path
- [x] Restart skips already-mined repos via the ledger
- [x] Clone children are registered (ctx.processes) and die with a stop
- [x] Clone slice test is the sister-side leg (deployed harness has no clone leg)

Note: supervisor registration is the ctx.processes child registry;
the daemon supervisor (ticket 10) inherits it.
