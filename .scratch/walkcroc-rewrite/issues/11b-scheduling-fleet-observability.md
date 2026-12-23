# 11b: Scheduling fairness, fleet health, and observability hardening

**What to build:** Split from ticket 11. Starvation guard so deepen and browser drain cannot starve pass-1 (per-cycle batch caps, frontier aging already orders old branches first), per-quantum deadlines counted and surfaced (slow quantum event, piece returns to durable queue), quarantine with expiry (park after N failures, retry once per long interval), per-worker fleet heartbeat with stuck-worker recycle, fleet readiness in watch, jittered retry on database-locked at checkpoint, disk-space guard degrading instead of corrupting, rotation for append-only results files, watch metrics (per-slice last duration, last error, quanta done/failed, heartbeat age, last checkpoint), and failure drills (disk-full, DB-locked, deleted-token mid-run).

**Blocked by:** 11a (lifecycle/readiness surface exists).

**Status:** done

- [x] Deepen/browser batches capped per cycle so pass-1 cannot starve; quarantine expires and retries long-interval
- [x] Per-worker heartbeat: stuck workers recycled with event, fleet readiness visible in watch/health
- [x] Watch exposes per-slice duration/error/quanta counters, heartbeat age, last checkpoint; results files rotate
- [x] Disk-low and DB-locked degrade instead of crashing; deleted-token drill fails closed
