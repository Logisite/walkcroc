# 19: Contract: delete raw persistence and hand migrator

**What to build:** Delete the raw-sqlite persistence paths and the bespoke schema migrator now that frontier and graph both run on SQLAlchemy. Schema evolution from here is Alembic migrations only: one migration per schema change, tested against old-shape fixture copies including damaged rows, with snapshot-before-migrate and refuse-startup-on-failure semantics preserved at daemon startup. Verified on a production copy with before/after counts, then deployed.

**Blocked by:** 17, 18

**Status:** done

- [x] No raw sqlite query paths remain in kernel persistence; the hand migrator is deleted
- [x] Alembic migration verified on a production copy: counts match before/after within explained deltas, damaged rows repaired or refused loudly
- [x] Daemon startup refuses on failed migration with backup intact and one structured event; rollback path rehearsed
