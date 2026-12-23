# 03: Registry, bootstrap, ctx, and the dns pilot slice

**What to build:** The slice contract end to end on the smallest slice: a registry mapping names to entry points, a composition-root bootstrap that builds the ctx (graph deposit port, frontier port, seed set, config section, out-dir, stop signal, failure log, process supervisor port) from configuration, and the DNS intel behaviour running through it on a test out-dir with loopback fixture DNS data. Deposit scoping and junk filtering happen once, in the deposit port.

**Blocked by:** 02 (kernel expand).

**Status:** done

- [x] DNS deposits land through the registry loop with correct provenance and scoping
- [x] A forced DNS failure lands in the failure log with attempt records
- [x] Adding the pilot required no edits outside its package, the registry, bootstrap, and its config section
- [x] Acceptance harness green through the new path for the DNS leg
