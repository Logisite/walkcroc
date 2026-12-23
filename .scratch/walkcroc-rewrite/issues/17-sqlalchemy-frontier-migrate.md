# 17: Migrate frontier persistence to SQLAlchemy

**What to build:** Move frontier operations (domain registration and status, visited records, durable branch queue, yielding queries, checkpoint, write probe, counts) onto the SQLAlchemy models from the expand ticket. Behaviour is identical: same statuses, same queue ordering, same resume semantics. The raw-sqlite frontier implementation remains in tree for the graph batch and rollback until contract.

**Blocked by:** 16

**Status:** done

- [x] Frontier test surface green against the SQLAlchemy-backed implementation
- [x] Branch-queue durability semantics preserved: budget-cut partials resume from recorded branches under the new path
- [x] Checkpoint performs a real WAL checkpoint through the new session handling
