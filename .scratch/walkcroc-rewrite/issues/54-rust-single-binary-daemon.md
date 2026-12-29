# 54: Rust walkcroc full port: single downloadable binary, no runtime deps

**What to build:** A Rust implementation of walkcroc as one static binary ( tens of MB ), replacing the Python runtime. The Python stack's failure modes on this host are the motivation: venv + uv cache + CPython + Playwright driver + browser cache (2.5G) are wiped or corrupted on every sandbox recycle, fill a 5GB home disk, and produce ENOSPC death spirals. One binary moves anywhere, needs no install step, and cold-starts in milliseconds (the Python 10ms startup target was never reachable). Scope is a FULL PORT, not a minimal rewrite or helper: the complete daemon (lifecycle, frontier/graph stores on the same SQLite schemas, every slice, loopback API on 127.0.0.1:6799, CLI as thin client, browser driving over CDP instead of Playwright). Deployment target is as fast as possible: download the one binary (Linux or Windows build), run it, done. Updates are the same binary replaced, sized in the tens-of-MB range, no package manager, no venv, no runtime install. The browser engine stays an external downloaded artifact (ticket 55). The acceptance harness is the parity gate for the whole port; Python remains the reference until the full port passes it.

**Blocked by:** none

**Status:** not-ready (unapproved proposal, no implementation authorized)

- [ ] `cargo build --release` produces one static binary (tens of MB) per platform (Linux, Windows) that runs the complete daemon (`serve`, `start`, `stop`, `watch`, `stats`, every slice) with no Python or package manager on the machine
- [ ] Update path is binary replacement only: download new tens-of-MB binary, swap, restart; no reinstall/rebuild steps
- [ ] Same on-disk schemas (frontier/graph sqlite) read and written by both implementations interchangeably
- [ ] Acceptance harness passes against the Rust binary (fixture site, full cycle, browser drain, clone header find, forced failure logged, intel/seeds slices)
- [ ] Cold start to daemon-ready under 1s; no venv, cache dirs, or package manager needed at runtime
- [ ] Data dir from a Python walkcroc resumes without migration surprises (or a tested one-way migration is shipped)
