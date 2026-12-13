# ADR-0001: daemon is the only host after the daemon milestone

Status: accepted (grilling round 1)

## Context

The migration needs a direct mode (CLI imports kernel and slices
in-process) so slices can be proven before the daemon exists, and
so offline inspection works while the daemon is down. The daemon
target makes the CLI a thin API client. Keeping both hosts forever
means every behaviour ships twice: once in-process, once behind
the API, with drift between the two.

## Decision

Direct mode exists only during the migration, as the bootstrap
parity host. At the daemon milestone it is retired: no client
subsystem can run slices without the daemon, and no client opens
the databases in daemon mode. Offline inspection of a crawl
directory becomes a daemon command against a stopped daemon's
data dir through the same API, or it does not happen.

## Consequences

- One host to reason about, one set of lifespan and shutdown
  semantics, one place where state handles live.
- Tests after the milestone drive the real daemon over loopback
  HTTP (the Downcroc acceptance shape), including slice tests
  through daemon fixtures with real adapters.
- The bootstrap module still builds the same ctx for both hosts
  during migration; retiring direct mode is deleting that host
  branch, not a refactor.
