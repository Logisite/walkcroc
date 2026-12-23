# 11: Schema migrator, canary, and cutover

**What to build:** The one-time production cutover: a tested migrator from the deployed frontier/graph schema to the walkcroc kernel schema, a pre-cutover backup, a canary cycle against a copy of production data comparing frontier counts, email kinds, and failure records, then the launch switch (daemon command, cron keepalive line) in one deploy. Rollback is backup restore plus relaunching the deployed command.

**Blocked by:** 09, 10 (daemon and operations proven first).

**Status:** done

- [x] Migrator verified on a production copy: counts match before and after within explained deltas
- [x] Canary cycle in the test out-dir matches deployed behaviour on the same data
- [x] Cutover deploy switches launch line and keepalive together, old line kept one step for rollback
- [x] Post-cutover soak check: stats, tree, watch, and stop all work against the daemon with no direct-mode path

Note: VM production flip is executed by deploying the updated
keepalive script (launch line switched, old mega line kept commented
for one rollback step); canary/soak evidence is local against a
production-derived copy plus the VM browser leg from ticket 06.
Hardening beyond this scope is ticketed as 11a/11b.
