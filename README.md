# WalkCroc

WalkCroc is an exhaustive, resumable crawler that finds small
AI-software startups, walks their sites, repositories, registries,
DNS records, and hiring threads, and extracts published personal
email addresses with provenance into a queryable graph. It is built
for lead generation: it finds and enriches companies and contacts,
and stops there.

WalkCroc v1 is a daemon, not a script. A single long-lived daemon
owns all crawl state (frontier, graph, browser fleet, config) and
serves a loopback-only API. The CLI, the watch view, and cron are
thin clients of that API. There is no direct-database mode.

## Architecture

```text
                    desired/*.toml (user intent)
                              |
                        daemon (reconciler)
          +-------------------+--------------------+
          |                   |                    |
      scheduler           supervisor           HTTP API
   (spec quanta,       (process groups,        (health, ready,
    fair queueing)      fleet, config           stats, emails,
          |              watcher, lock)          tree, watch,
          v                   |                   export, stop)
   +-------------+            v                    |
   |   slices    |      browser fleet              |
   | http,       |      (persistent workers,       |
   | browser,    |       pull from queue)         CLI / cron
   | clone, dns, |                                 /
   | registries, |                                /
   | hn, graph)  | <-----------------------------+
   +------+------+
          |
   +------+---------------------------------------+
   |                 kernel core                  |
   | frontier · graph · extract · fetcher · robots |
   | scheduler (filter/classify) · config · migrate|
   +------------------------------------------------+
```

- **Kernel** (`src/walkcroc/kernel/`): host-free domain core. The
  SQLite frontier (resume state, durable branch queue, browser
  queue) and graph (nodes/edges with provenance), extraction,
  polite fetching (robots, delays, `Retry-After`), and email
  classification (junk/generic/placeholder filtering at deposit).
- **Slices** (`src/walkcroc/slices/`): vertical behaviours, one
  package each (http walk, browser walk, clone mining, DNS,
  registries, HN intel, graph expansion). Slices never import each
  other; they communicate through kernel data — the frontier branch
  queue, graph deposits, the browser queue, config, and the failure
  log. Each slice exposes `collect(ctx)` and optionally `quanta(ctx)`
  for granular scheduling.
- **Daemon** (`src/walkcroc/daemon/`): lifecycle (flock instance
  lock with pid, per-run 0600 bearer token, `service.json`
  registry), supervision (process groups, config watcher, browser
  fleet with graceful resize and respawn), desired-state specs,
  and the loopback API.
- **Bootstrap** (`src/walkcroc/bootstrap/`): the composition root
  and the two execution modes. *Cycle mode* iterates enabled
  slices in registry order. *Reconcile mode* converges declared
  specs: per-spec quanta in weighted fair order, checkpointed
  after every quantum, crash-isolated so a failed piece returns
  to its durable queue.
- **CLI** (`src/walkcroc/cli/`): thin httpx client plus `serve`
  and `init`. No database access anywhere in the client.

The browser fleet is daemon-owned: persistent Camoucat workers
(formerly Camoufox) are fed by a continuous drainer thread that owns
the browser queue for the daemon's lifetime, so browsers keep
rendering while the cycle is elsewhere; the cycle emits no browser
pieces while the drainer runs. Workers launch their browser lazily on
the first task. Resizing drains excess workers after their current
page; survivors keep pulling. Dead workers are respawned with backoff
and a structured event, a batch interrupted by a worker death is
abandoned and its rows stay queued, and init failures latch
unavailable instead of crash-looping. On hosts without a GPU the
`block_webgl` config option skips the browser's host GPU probe.

## Quickstart

Requires Python 3.12+.

```bash
uv sync
uv run walkcroc init            # scaffolds config.toml + desired/example-hunt.toml
uv run walkcroc start           # detached daemon (same flags as serve)
```

In a second terminal:

```bash
uv run walkcroc status                          # per-spec convergence
uv run walkcroc watch                           # live snapshot stream (today first)
uv run walkcroc stats                           # frontier + graph + today counts
uv run walkcroc emails example.dev              # published addresses + provenance
uv run walkcroc export > emails.tsv             # tap the full export to a file
uv run walkcroc export --format jsonl --out emails.jsonl
uv run walkcroc fetch https://example.dev/team  # clean text of one page (--json: full payload)
uv run walkcroc restart                         # stop via the API, then start again
uv run walkcroc stop                            # graceful drain, then exit
```

`serve` runs in the foreground; `start`/`restart` detach the same
launch through the service layer (`daemon/lifecycle.py`). Pass
`--out-dir` to `start`/`restart`/`serve` when you keep crawl state
outside the default `~/.local/share/walkcroc` — restarting with a
different data directory starts a fresh frontier and graph.

Declare intent in `~/.local/state/walkcroc/desired/*.toml`
(generated by `init`, safe to edit and commit to your dotfiles):

```toml
schema_version = 1

[spec]
name = "hunt"
kind = "hunt"                 # hunt | exhaust | drain | audit
priority = 10
completion = "continuous"     # continuous | exhausted | until_emails:<n>

[targets]
domains = ["example.dev"]
selectors = ["pending"]       # pending | partial | yielding | browser_queue

[behaviours]
http = true
browser = true
clone = false
intel_dns = true

[caps]
max_pages_per_domain = 25
browser_workers = 4
```

```bash
uv run walkcroc plan desired/my-hunt.toml   # dry-run diff, executes nothing
uv run walkcroc apply desired/my-hunt.toml  # validate + atomic-write; daemon picks it up
```

`config.toml` holds machine-local daemon settings only (bind, caps
defaults, toggles, `[daemon] timezone`, `[crawl] respect_robots`,
`[browser] browser_max_batches` / `block_webgl` / `browser_provision`).
The `[crawl]` section also carries cross-domain link seeding
(`link_seeding`, on by default; `link_seed_max_per_page`,
`link_seed_max_per_cycle`, `link_seed_denylist`): priority-path links
to new domains register them as pending seeds with a `links_to` edge.
Behaviour belongs in specs. The daemon mode is chosen at startup:
`[daemon] mode = "cycle" | "reconcile"` in config (restart-required,
reported in health), or `serve --mode`. With specs present, `auto`
selects reconcile. Most fields hot-reload within a second (resize and
timezone included); unknowns are rejected, never silently ignored.

## Output formats

Everything is machine-readable. The API is the primary surface:

- `GET /api/health` — liveness only: status, service, phase,
  config version, restart-required fields, pid, uptime
- `GET /api/ready` — readiness: DB write probe + fleet state,
  503 when degraded
- `GET /api/stats` — frontier domain counts, visited URLs, graph
  node kinds and edge count, plus a `today` activity block
- `GET /api/emails?domain=&limit=&offset=` — paginated emails with
  `found_on` provenance (per-domain shape preserved and extended,
  all-emails when no domain is given)
- `GET /api/tree?domain=` — frontier status and queued branches
- `GET /api/graph/pagerank`, `/api/graph/communities`,
  `/api/graph/path`, `/api/graph/bridges`, `/api/graph/cores`,
  `/api/graph/influence`, `/api/graph/cliques`,
  `GET /api/neighbors` — graph analysis queries (NetworkX); the CLI
  mirrors them as verbs
- `GET /api/watch` — snapshot: phase, mode, specs, per-slice and
  per-spec quantum metrics, heartbeat age, last checkpoint, fleet
  and browser-drain counters, uptime, recent failures, and the
  `today` block (pages, new domains, emails by kind, per-hour rows,
  trailing 7-day table; calendar day in the configured timezone)
- `GET /api/status` — per-spec convergence state
- `POST /api/scrape` — fetch one URL on demand (static extraction, rendered
  fallback for thin pages): `{url, final_url, status, title, text, links,
  emails}`; private/link-local targets refused unless
  `crawl.scrape_allow_private` is set, bounded by `crawl.scrape_timeout_seconds`
- `POST /api/plan` — validate a spec against live frontier state
- `POST /api/stop` — idempotent graceful drain

On disk, the data dir holds `state.json` (checkpoint after every
quantum: frontier/graph stats plus metrics), `heartbeat`,
`http_results.jsonl`, `browser_results.jsonl`,
`deep_results.jsonl`, `failures.jsonl`, `events.jsonl`,
`browser_queue.jsonl`, and the SQLite stores `frontier.db` /
`graph.db`. The state dir holds `service.json`, `daemon.token`,
`config.toml`, `desired/`, and structured event logs. Emails with
provenance are also available without SQLite: `walkcroc export`
writes TSV (`email<TAB>source_url` per pair) or JSONL
(`{"email": ..., "found_on": [...]}`) to stdout or a file.

## Operations

- **Locking**: a second `serve` is refused by the flock instance
  lock, naming the running pid. A stale lock from a dead pid is
  stolen cleanly at next start; orphaned browser/clone groups are
  reaped before work is accepted.
- **Auth**: loopback bind only, Host allowlist, constant-time
  bearer token (per-run, 0600), auth failures logged. Health is
  public; everything else is gated. Bounded concurrency sheds
  overload with 503 instead of unbounded threads.
- **Config**: schema-validated TOML, debounced watcher, last-good
  rollback on invalid files, restart-required fields reported in
  health and reload events, version counter visible in the API.
  `browser_workers` resizes the live fleet between browser pages.
- **Migration**: the daemon snapshots both databases (SQLite
  backup API) before running pending schema migrations at
  startup, backfills damaged rows with counted repairs, verifies
  per-table counts before/after, and refuses startup on failure
  with the last-good backup intact. Rollback is restoring the
  snapshot.
- **Stop**: drains to the current quantum boundary, SIGTERM grace,
  then SIGKILL, verifies every registered process group dead and
  reaped, checkpoints (WAL truncate), releases lock and token.
  CLI `stop` falls back to registry-pid signal escalation when
  the API is unreachable. A second signal force-exits.

## Development

One chained gate, no piecemeal test runs:

```bash
uv run python scripts/gate.py            # lint, types, tests, metrics
uv run python scripts/gate.py --lint     # single stage
```

Stage logs land in `logs/gate/`. The gate enforces Ruff (including
annotations, security, and style rules), BasedPyright strict,
pytest, Radon/Xenon/Vulture complexity and dead-code checks, a
400-line module-size limit (`scripts/module_size.py`), and the
AGENTS.md contract inventory (`scripts/contract.py`: every rule is
checked mechanically or explicitly marked for review).

Tests use real adapters only: temp SQLite files, loopback fixture
servers, real local git repos, and real Camoucat where installed
(browser legs skip where it is absent and run on the VM). The
acceptance harness in `tests/acceptance/` drives this tree
alone against a loopback fixture through collapsed cycles.

## Dashboard client

`clients/dash/` is a shipped terminal dashboard written in Blood
(`blood new`, requires Clang 16+): a thin loopback API client with
floating navigation, full mouse and touch support, and braille-plot,
meter and sprite widgets — starting from the widgets and growing
into per-view screens (overview, domains, graph, activity, logs,
control). It reads the same `/api/watch` snapshot as the CLI; it
never opens the databases.

## Project status

v1.0.0. Compatibility protects user data and config, not
inherited buggy behaviour: fixes ship with a migration/backfill
in the same change and call out old vs new semantics. Deployment
keeps the previous launch line commented in
`scripts/keepalive/ping-vm.sh` for one rollback step.

Licence: see `LICENSE`.
