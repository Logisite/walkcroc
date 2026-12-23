# 09: Daemon milestone: serve, API, thin CLI

**What to build:** The daemon host: serve command with instance lock, service registry, per-run bearer token, and structured startup failure handling; a loopback-only API (default port 6799) exposing health, stats, sampled emails, walk tree, and watch state snapshot; CLI commands and the watch view switched to API clients over that surface. Direct mode is retired at this milestone per ADR-0001.

**Blocked by:** 08 (orchestrator collapsed onto the registry).

**Status:** done

- [x] Daemon starts locked-down on loopback, health endpoint public, everything else token-gated
- [x] CLI stats, emails, tree, and watch render from API responses with no database access in the client
- [x] Second daemon start is refused by the instance lock with the running pid named
- [x] Startup failure (bad config, migration failure) produces one structured event, no raw traceback
