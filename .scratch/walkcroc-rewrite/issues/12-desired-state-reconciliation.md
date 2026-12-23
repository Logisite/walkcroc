# 12: Desired-state reconciliation (declarative specs, daemon as reconciler)

**Status:** done

**Blocked by:** 11 (cutover core), 11a/11b (daemon hardening).

## Reframe

There are no cycles, jobs, or mega loops in v1 thinking. The daemon
is a reconciler: users declare desired state in TOML spec files;
the daemon continuously diffs desired vs observed (frontier, graph,
fleet, config) and emits quanta to close the gap. Convergence is
the steady state, not a command.

Three layers, kept separate:

- `config.toml` — machine-only daemon state: bind host/port, paths,
  fleet size, disk guard. Changed rarely, hot-reloaded, restart-
  required fields reported. Nothing behavioural lives here anymore.
- `desired/*.toml` — user-owned intent documents. One file per goal.
  The daemon never writes them (only `init` scaffolds). Rollback is
  reverting the directory in git; the reconciler converges away.
- CLI flags — transport only (`--state-dir`, file paths). No
  behavioural flag soup at startup.

## Spec schema (version 1)

```toml
schema_version = 1

[spec]
name = "hunt"
kind = "hunt"            # hunt | exhaust | drain | audit
enabled = true
priority = 10            # fairness weight vs other specs
completion = "continuous"  # continuous | exhausted | until_emails:<n>

[targets]
domains = ["example.dev"]          # explicit targets
selectors = ["pending"]            # pending | partial | yielding | browser_queue

[behaviours]
http = true
browser = true
clone = false
intel_dns = false
intel_registries = false
intel_hn = false
graphwalk = false

[caps]
max_pages_per_domain = 25
max_depth = 3
domain_time_budget = 180
delay_seconds = 0.5
browser_workers = 4
browser_batch_pages = 20
max_domains_per_iteration = 20
clone_orgs = ["Skyvern-AI"]
```

Rules:

- Unknown sections/keys, wrong types, and out-of-range values are
  validation errors. An invalid file never replaces the last-good
  spec in memory; a structured `spec.reload_failed` event is emitted.
- Restart-required fields (daemon host/port) are rejected in specs —
  they belong to `config.toml` only.
- Kinds constrain meaning: `hunt` = continuous discovery over
  selectors, `exhaust` = deepen yielding domains until exhausted,
  `drain` = browser queue only, `audit` = intel/clone only.
- Caps inherit: spec `[caps]` > `config.toml` > built-in defaults.

## Reconciler

- A watcher polls the desired directory (debounced, like config):
  added/changed files are parsed, validated, hashed; the in-memory
  spec registry is swapped atomically per file.
- Each iteration, the scheduler emits quanta per spec in weighted
  fair order (priority plus aging across iterations), bounded per
  spec per iteration by `max_domains_per_iteration`: one HTTP domain
  walk, one browser batch (<= `browser_batch_pages` queued pages),
  one clone repo, one intel domain.
- Between quanta: checkpoint (state.json with per-spec metrics),
  heartbeat, stop poll, config poll. A crashed quantum logs a
  failure, its piece stays in the durable frontier/browser queue
  for retry, and the scheduler moves on — poison targets quarantine
  after N failures within the hour, then expire.
- Starvation is structural: clone-heavy specs cannot block HTTP
  specs; deepen quanta are emitted by `exhaust` specs only, in
  their own fairness share.
- Provenance: every quantum event and checkpoint metrics entry
  carries spec name + spec content hash. Graph deposits keep their
  page source; spec attribution lives in events/metrics (schema
  change for edge-level provenance is a later ticket).
- Completion: `exhausted` specs whose selectors return no targets
  report `satisfied`; `until_emails:<n>` reports satisfied once the
  spec's attributed email count reaches n; `continuous` never
  completes. Disabled specs report `paused`.

## CLI

- `walkcroc init [--state-dir D] [--force]` — scaffolds a commented
  default `config.toml` (generated from the live schema/defaults so
  docs cannot drift), `desired/example-hunt.toml`, and the state
  dirs. Idempotent: existing files are kept unless `--force`.
- `walkcroc apply <spec.toml>...` — validate locally, then write
  atomically (temp file, fsync, replace) into the desired dir. The
  daemon watcher picks changes up within a poll interval; no
  restart, no lifecycle POST.
- `walkcroc plan <spec.toml>` — dry run: daemon validates the spec
  text (`POST /api/plan`), resolves targets against live frontier
  state, and reports per-target pending/partial/done counts plus
  projected first-iteration quanta. Nothing is executed.
- `walkcroc status` — per-spec convergence view from
  `GET /api/status`: name, kind, hash, state
  (converging/satisfied/paused/invalid), quanta done/failed,
  last error, config version.
- Existing commands (`serve`, `stats`, `emails`, `tree`, `watch`,
  `export`, `stop`) keep working unchanged. With no desired
  directory (or no specs), the daemon falls back to today's
  config-driven cycle behaviour exactly.

## API additions

- `POST /api/plan` `{spec: "<toml text>"}` ->
  `{valid, errors, targets: [{domain, status}], projected_quanta}`.
  Token-gated, like everything except health.
- `GET /api/status` -> `{specs: [...], config_version,
  restart_required}`; also embedded in `/api/watch` snapshots.
- `GET /api/emails` gains the export surface from the original
  ticket-12 scope: no-domain = paginated all-emails with
  `found_on` provenance, `walkcroc export` taps TSV/JSONL to
  stdout or file through this endpoint.

## Acceptance criteria

- [x] Spec loader validates (kinds, caps, unknown keys, types,
      ranges), keeps last-good on invalid files with a structured
      event, and debounces torn writes
- [x] Reconciler emits fair per-spec quanta with checkpoint, stop
      poll, and crash isolation between quanta; a spec with no
      remaining targets reports satisfied, disabled reports paused
- [x] `init` scaffolds config + example spec idempotently;
      `apply` lands specs the watcher accepts without restart;
      `plan` diffs a spec against live frontier without executing
- [x] `status` shows per-spec convergence; watch snapshot carries
      spec state, config version, and restart-required list
- [x] Export taps emails-with-provenance to stdout/file (TSV/JSONL)
      through the API with pagination, no direct DB access
- [x] Legacy no-specs daemon behaviour unchanged (existing gate
      suite green); single chained gate green; exactly one commit
