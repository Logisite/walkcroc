# Evaluation: browser backends (Camoufox vs nodriver/zendriver vs Patchright)

Date: 2026-12-14. Question: should the fleet gain or switch to a
second browser backend?

## Evidence from production

The deployed Camoufox fleet has produced 2,491 browser results
against 110 browser failures (4.2%) since the flip. Failure
classes in failures.jsonl: browser closed (44, handled by
respawn-and-retry), page timeouts (32), SSL errors (20), unknown
host (12), connection reset/download (4). Bot-wall blocks are
not a measurable failure class in production data; failures are
network, TLS, and dead-target dominated.

## Landscape (from 2026 public benchmarks)

- Camoufox (current): strongest deep fingerprinting (engine-level
  spoofing), slowest and heaviest per instance, Firefox signature
  is itself distinctive, MIT-licensed core.
- nodriver: CDP-direct Chrome control, no WebDriver layer to
  fingerprint, fastest and lightest, best hard-block results in
  public benchmarks; AGPL-3.0 licence is a serious constraint
  for redistribution.
- zendriver: maintained nodriver fork; licence and maintenance
  posture need checking before any adoption.
- Patchright: cleanest Playwright drop-in, patches CDP leaks at
  startup, Apache-2.0, but weaker against deep fingerprinting
  than Camoufox.

## Decision

Keep Camoufox as the fleet backend. Production failure evidence
does not show bot-wall dominance, switching costs a new
automation API and a new binary provisioning story, and the
AGPL terms on nodriver make it a poor default. Revisit if
browser failure classes in watch/failures shift toward
challenge/blocked outcomes; a second backend would then slot in
behind the fleet port as a per-profile choice, not a migration.
