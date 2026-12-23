# 16: SQLAlchemy/Alembic expand

**What to build:** Expand step of the persistence wide-refactor: introduce SQLAlchemy declarative models and a session factory beside the existing raw-sqlite kernel paths, plus an Alembic environment whose baseline migration reproduces current schema version 2 exactly (frontier and graph tables, indexes, meta). Nothing reads the new models yet; the daemon, migrator, and all behaviour are unchanged. This is the expand half of expand-contract: the new form exists beside the old so later batches can migrate without a big bang.

**Blocked by:** 13 (API layer settled first)

**Status:** done

- [x] Alembic baseline migration creates a database byte-identical in schema to version 2 and downgrades cleanly
- [x] Models cover every kernel table and index; session factory honours the existing busy-timeout and WAL settings
- [x] Existing migrator, canary, and soak tests pass untouched against the expanded tree
