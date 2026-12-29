# 54: Rust walkcroc binary: single-file daemon, no runtime deps

**What to build:** A Rust implementation of walkcroc as one static binary ( tens of MB ), replacing the Python runtime. The Python stack's failure modes on this host are the motivation: venv + uv cache + CPython + Playwright driver + browser cache (2.5G) are wiped or corrupted on every sandbox recycle, fill a 5GB home disk, and produce ENOSPC death spirals. One binary moves anywhere, needs no install step, and cold-starts in milliseconds (the Python 10ms startup target was never reachable). Scope is the full daemon: lifecycle, frontier/graph stores (SQLite via rusqlite, same schemas), slices, loopback API on 127.0.0.1:6799, and the CLI as thin client. The browser engine stays an external downloaded artifact (ticket 55), driven over CDP rather than Playwright. Migrate slice by slice behind the existing kernel port contracts; the acceptance harness is the gate at each step. Python implementation remains the reference until parity.

**Blocked by:** none

**Status:** not-ready (unapproved proposal, no implementation authorized)

- [ ] `cargo build --release` produces one static binary under 50MB that runs `serve`, `start`, `stop`, `watch`, `stats` with no Python on the machine
- [ ] Same on-disk schemas (frontier/graph sqlite) read and written by both implementations interchangeably
- [ ] Acceptance harness passes against the Rust binary (fixture site, full cycle, clone header find, forced failure logged)
- [ ] Cold start to daemon-ready under 1s; no venv, cache dirs, or package manager needed at runtime
- [ ] Data dir from a Python walkcroc resumes without migration surprises (or a tested one-way migration is shipped)
