# 13: FastAPI daemon API with generated OpenAPI

**What to build:** Replace the hand-rolled stdlib HTTP handler with a FastAPI application served by uvicorn behind the existing server handle. The operator-visible surface is unchanged end to end: liveness-only health, readiness probe (DB write + fleet), stats, paginated emails with provenance, tree, watch snapshot, status, plan, and stop, with loopback bind, Host allowlist, constant-time bearer auth, request ids, bounded concurrency (503 shedding), socket timeouts, and structured errors all preserved. The generated OpenAPI document is served at /docs. CLI clients and the reconciler/cycle modes are untouched.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] Daemon API routes respond identically to the stdlib version (health public, everything else token-gated, bad Host refused, saturated requests shed with 503)
- [x] OpenAPI schema is generated and served; route request/response shapes are declared as models, not hand-built dicts
- [x] Serve lifecycle unchanged: flock lock, migration-before-work, token issue/clear, graceful drained shutdown, second-start refusal naming the pid
- [x] Daemon and CLI test suites green against the new stack with no behavioural deltas in statuses or payloads
