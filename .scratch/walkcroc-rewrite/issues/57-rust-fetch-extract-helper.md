# 57: Rust fetch/extract inside the full port (not a standalone helper)

**What to build:** Fetch and HTML/PDF email extraction implemented in Rust as part of the full port (ticket 54), in-binary, behind the same kernel port contracts. NOT a standalone helper binary and NOT a minimal first step: the port ships whole or not at all. Inputs and outputs stay identical (URL in, emails with provenance and kind out), so every slice above it is untouched. Driven over stdio JSON or a loopback socket; the supervisor port owns the child process exactly like browser workers today. Benchmarked against the Python path on the acceptance fixture site and a sample of real domains: parity of deposited emails, then speed and memory. This ticket de-risks 54/55/56 by proving the seam before the daemon rewrite.

**Blocked by:** none

**Status:** not-ready (unapproved proposal, no implementation authorized)

- [ ] In-binary fetch/extract deposits identical email sets to the Python path on the acceptance fixture and on 50 sampled real domains
- [ ] PDF extraction covers the same cases as the current pdf-oxide dispatch (or documents the delta with a fixture)
- [ ] No child processes: fetch/extract run in-process; daemon stop leaves nothing behind
- [ ] Measured: pages/sec and peak RSS reported vs Python path; no regression in correctness
- [ ] Covered by the full-port parity gate in ticket 54; no Python fallback in the shipped binary
