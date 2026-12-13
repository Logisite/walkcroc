# Glossary

Terms as used in `proposal.md` and `AGENTS.md`. When a term here
and code disagree, code wins and this file gets updated in the
same change.

**Slice**: one self-contained package owning one scrape behaviour
end to end (discovery, extraction, deposit, failures, tests),
exposed through one `collect(ctx)` entry point.

**Kernel**: the host-free domain core and its ports: frontier,
graph, extract, scheduler rules, config schema, paths, logging.
Imports nothing outbound. Used identically by daemon and direct
hosts.

**Daemon**: the long-running host process. Owns lifecycle,
supervision, the loopback API, and all crawl state handles.
Contains its own pure policy core (supervision, shutdown, reload
rules) separate from mechanics adapters.

**Port**: an interface a slice or kernel module depends on
instead of a concrete implementation. Driven ports (outbound)
include deposit, frontier, fetch, failure log, and process
supervision. `collect` is the slice driving port.

**Adapter**: a concrete implementation of a port. Driven
adapters: SQLite store, httpx fetcher, Camoufox pool, git
subprocess, DNS and HTTP clients. Driving adapters: CLI
commands, daemon API endpoints, cron keepalive, slice entry
points.

**Supervisor**: the daemon subprocess authority. Every child
process is registered with it (role, owning slice, pid, process
group, start time). It health-checks, respawns crashed workers
per policy, and terminates all registered groups on shutdown
before the daemon exits.

**Branch queue**: durable per-domain list of discovered but
unfetched URLs in the frontier, ordered by priority then FIFO.
The resumable tree frontier.

**Partial domain**: a domain whose walk stopped on budget with
branches still queued. Resumed at the head of the queue next
cycle instead of being marked done.

**Deepen**: a second, deeper HTTP walk over domains that yielded
mail in pass 1, with larger page and depth budgets.

**Drain**: rendering queued JS-empty or failed pages from the
browser queue, as mini walks following priority links.

**Reorganise**: the per-cycle kernel pass that junk-sweeps,
prunes off-seed noise and generic boxes, reclassifies email
kinds, and prunes email-less persons.

**Ctx**: the per-cycle context handed to every slice: graph and
frontier ports, seed set, config section, out-dir, stop signal,
failure log, process supervisor port.

**Cutover**: switching production from the deployed crawler to
the walkcroc daemon, including the one-time schema migration
and cron launch-line switch.
