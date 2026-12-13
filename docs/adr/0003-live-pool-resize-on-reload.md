# ADR-0003: config reload resizes pools live

Status: accepted (grilling round 1)

## Context

Worker counts are the knob operators reach for first when a lane
is starved or thrashing. Making them restart-required means
every tuning change costs a daemon restart and a lost cycle
position. The supervisor already owns drain and respawn
mechanics, so resize is mostly policy.

## Decision

Worker counts reload live. On a reload that changes pool sizes,
the owning slice drains its pool (finish current pages, stop
accepting new tasks), the supervisor terminates the old process
groups and verifies them dead, and the slice respawns at the new
size. Caps, delays, and toggles also reload live. Only daemon
host and port are restart-required, marked in the schema.

## Consequences

- Tuning a busy daemon never costs a cycle or a restart.
- Resize events are structured log events with old and new
  sizes, so utilisation changes stay attributable.
- A failed resize (new pool cannot start) rolls back to the old
  size and keeps the last-good config running.
