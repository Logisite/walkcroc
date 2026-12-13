# ADR-0002: slice owns its pool, supervisor tracks and kills

Status: accepted (grilling round 1)

## Context

Browser rendering needs a pool of Camoufox worker processes with
slice-specific semantics: respawn on crash, retry the walk once,
degrade after repeated crashes. A generic supervisor that owns
pools would have to learn browser-specific recovery rules. A
slice that spawns raw subprocesses defeats shutdown accounting.

## Decision

The browser slice owns its pool lifecycle (build, resize, respawn,
retry policy) through its own submodules. Every spawn goes
through the daemon supervisor port: the supervisor registers the
process (role, slice, pid, process group, start time), health
checks it, and is the only authority that terminates process
groups at shutdown. The slice decides when workers exist; the
supervisor decides how they die.

## Consequences

- Shutdown ordering stays in one place (the supervisor), as does
  verified-dead checks and orphan scans.
- Crash and respawn rules live with the behaviour that
  understands them.
- New slices that need processes (clone mining git children)
  follow the same split without new daemon code.
