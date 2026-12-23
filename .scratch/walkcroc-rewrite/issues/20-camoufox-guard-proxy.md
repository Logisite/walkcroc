# 20: Camoufox guard proxy path

**What to build:** Route all browser fleet traffic through a guard proxy layer the daemon supervises: per-worker proxy endpoints from config, proxy health probes, dead-proxy detection with failover to a healthy endpoint, and strict fail-closed behaviour, if no healthy proxy is available, browser work pauses instead of leaking the host IP. Proxy credentials never appear in logs, events, or API responses (endpoints are referenced by alias). Direct (no-proxy) operation remains available when no proxies are configured.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] Fleet workers only browse through configured proxy aliases after a health check; unconfigured proxies mean unchanged direct behaviour
- [x] Killing a proxy endpoint mid-batch fails its pages closed (queued for retry, no direct-IP fallback) and fails over to the next healthy alias
- [x] No proxy credentials in logs, events, API responses, or error messages; health/watch expose alias health counts only
