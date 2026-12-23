# 10: Supervisor shutdown, stop API, and live config reload

**What to build:** The operations surface of the daemon: stop endpoint that drains slices, terminates and verifies every registered process group dead and reaped, then checkpoints and releases the lock; CLI stop as a client call with signal escalation as fallback; and the config watcher hot-reloading caps, delays, toggles, and worker counts live (pool resize drains and respawns under the supervisor, rolling back to the old size on failure), with structured reload events.

**Blocked by:** 09 (daemon serve and API exist).

**Status:** done

- [x] Stop with browser workers active leaves no child or grandchild processes behind
- [x] Worker count change resizes the pool live and logs old and new sizes
- [x] Invalid reload keeps the last-good config running and logs the structured error
- [x] Restart-required fields (host, port) are marked in schema and reported, not silently ignored
- [x] Killed worker browser is respawned and its walk retried once, recorded in the event log (transferred from ticket 06: pool reset-and-retry-once path is in place; supervisor-owned respawn and event-log recording land here)

Note: browser-pool stop test is Camoufox-gated (VM leg); process-group
termination incl. grandchildren is locally tested. Respawn recording
lands as browser.respawned events from the slice account path.
