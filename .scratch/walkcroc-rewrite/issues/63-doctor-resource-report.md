# 63: walkcroc doctor: per-part RAM, space and bloat report

**What to build:** `walkcroc doctor` CLI verb reporting how much every part consumes, with no new dependencies: daemon RSS and thread count from `/proc/<pid>/status`, child (browser fleet worker) RSS by scanning `/proc` ppid links, free disk, per-file sizes for graph/frontier DBs and the largest files in the out-dir, plus API metadata (phase, per-spec quanta, re-rank worker stats, fleet alive/target, browser queue length). This is the bloat watch: re-rank passes and panel growth are visible before they hurt. Verified live via the CLI itself, no new test files.

**Blocked by:** 61, 62

**Status:** done

- [x] `walkcroc doctor` prints daemon RSS/threads and each child worker's RSS
- [x] DB file sizes and free disk shown; growth between runs is comparable
- [x] Per-spec quanta and re-rank stats included when the daemon is reachable; degrades gracefully when it is not
