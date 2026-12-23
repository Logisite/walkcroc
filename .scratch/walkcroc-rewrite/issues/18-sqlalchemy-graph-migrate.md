# 18: Migrate graph persistence to SQLAlchemy

**What to build:** Move graph operations (node upsert/lookup, edges, email export with provenance, people lookups, stats, neighbourhood queries) onto the SQLAlchemy models. Email export counts and provenance groupings must reconcile exactly with the raw implementation on the production-shaped fixtures.

**Blocked by:** 16 (parallel with 17)

**Status:** done

- [x] Graph test surface and export counts green against the SQLAlchemy-backed implementation
- [x] Provenance export rows identical to the raw implementation on shared fixtures (emails, sources, ordering)
- [x] Deposit classification behaviour unchanged (kernel deposit rules still applied once, at the port)
