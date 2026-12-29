# 55: walkcroc provision/download: on-demand artifacts via CLI

**What to build:** The Rust binary ships alone; everything else it needs is fetched on demand by explicit CLI verbs, the way `camoucat fetch` works today but as a first-class walkcroc feature. `walkcroc provision` (and `walkcroc download <name>`) resolves, downloads, verifies (sha256), and installs: the browser engine binary, extractor model files if any, and geo/seed data packs. Installs land under a user data dir (`~/.local/share/walkcroc/provisioned/`), never in `/tmp`, with a lock file so concurrent runs cannot race the download (the FileExists/429 storm pattern from the Python fleet). A `walkcroc provision --check` reports what is present/missing/stale. The daemon at boot checks provisioned artifacts and refuses browser slices (not the whole daemon) when they are missing, with a structured event naming the exact command to run. This kills the recycle-wipe class of failures: `/tmp` is never load-bearing.

**Blocked by:** 54

**Status:** not-ready (unapproved proposal, no implementation authorized)

- [ ] `walkcroc provision` installs the browser engine with sha256 verification and an flock; concurrent invocations serialize
- [ ] `walkcroc provision --check` exits nonzero listing missing artifacts and the command that fixes each
- [ ] `walkcroc download <name>` fetches one named artifact on demand and prints its installed path and size
- [ ] Boot with a missing browser disables only browser slices; HTTP/clone/intel keep running and the event log says `run: walkcroc provision`
- [ ] Wiping /tmp changes nothing: restart after recycle is `daemon.ready` with fleet alive in under 2s
