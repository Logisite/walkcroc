# ADR-0004: one schema migration at cutover, backed up first

Status: accepted (grilling round 1)

## Context

The deployed crawler accumulated schema pragmatically: frontier
and graph tables shaped by fixes over time. Byte-compatible
reuse would freeze that shape into the new kernel forever, and
every future evolution pays interest. A one-time migration at
cutover is the cheapest moment to clean it because the new
kernel is being proven against copies of production data during
the canary anyway.

## Decision

Cutover includes one tested schema migration from the deployed
frontier/graph shape to the walkcroc kernel shape, run against
a pre-cutover database backup. The canary migrates a copy and
compares counts (domains by status, emails by kind, queued
branches) before production migrates. Rollback is restoring
the backup and relaunching the deployed crawler. After
cutover, schema evolution uses normal forward migrations.

## Consequences

- Cutover day has a data step, so it needs a rehearsed migrator
  and a verified backup restore before the launch line switches.
- The new kernel starts from a clean schema instead of
  inheriting prototype shapes.
- Rollback after cutover requires the backup, not just the old
  binary, until the new daemon has run clean for one agreed
  soak period.
