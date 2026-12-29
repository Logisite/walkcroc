# 57: Rust fetch/extract helper: first migrated hot path

**What to build:** The first Rust component behind the existing kernel ports, as a proof of the migration seam: a small Rust helper (or in-binary module) replacing Python httpx fetch + HTML/PDF email extraction. Inputs and outputs stay identical (URL in, emails with provenance and kind out), so every slice above it is untouched. Driven over stdio JSON or a loopback socket; the supervisor port owns the child process exactly like browser workers today. Benchmarked against the Python path on the acceptance fixture site and a sample of real domains: parity of deposited emails, then speed and memory. This ticket de-risks 54/55/56 by proving the seam before the daemon rewrite.

**Blocked by:** none

**Status:** not-ready (unapproved proposal, no implementation authorized)

- [ ] Helper deposits identical email sets to the Python fetch/extract path on the acceptance fixture and on 50 sampled real domains
- [ ] PDF extraction covers the same cases as the current pdf-oxide dispatch (or documents the delta with a fixture)
- [ ] Child is supervisor-registered, dies with the daemon, leaves no orphans on stop
- [ ] Measured: pages/sec and peak RSS reported vs Python path; no regression in correctness
- [ ] Kill switch in config falls back to the Python path without a code change
