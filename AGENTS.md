# walkcroc

Always-on crawler daemon: resumable web walks, browser walks, clone
mining, and intel collectors extracting every published email with
provenance into one relationship graph. Python, uv, SQLite, httpx,
Camoufox. This file is the agent contract for the architecture described
in `proposal.md`. When the two disagree, code wins and this file
gets updated in the same change.

This package is the product. It develops against its own test
out-dirs only; production state lives in the daemon data dir.

## Architecture in one paragraph

Vertical hexagonal: self-contained slices own one scrape behaviour
end to end, hexagonal ports own the dependency rules, and a pure
kernel core sits in the middle. Slices are driving adapters that
call kernel ports. External systems enter through driven adapters
inside the owning slice. The daemon is the host: it owns lifecycle,
supervision, and the loopback API. The kernel stays a sibling of
the daemon module, never nested under it, because direct mode,
slice tests, and the acceptance harness use the kernel host-free.
The daemon module carries its own pure policy subpackage
(supervision, shutdown, reload rules); mechanics live in adapters
around it.

## Modularity

Everything is a module with one job, a small public surface, and
private internals. This is enforced by structure, not by review
vigilance:

- **Dependency direction is one-way.** `cli` and `daemon` depend
  on slices and kernel ports. Slices depend on kernel ports only.
  Kernel modules depend on nothing outbound. No module imports
  upward, sideways into a sibling slice, or into the composition
  root. If a change needs a new edge in that graph, the design
  is wrong, not the graph.
- **Public surfaces are declared.** Each module exposes its entry
  points (slice `collect`, kernel port callables, CLI commands)
  and keeps submodules private by convention. Importing another
  module's internals is a defect, even when it is convenient.
- **No god modules, no dumping grounds.** Orchestrator, CLI entry
  point, and bootstrap stay thin dispatch and wiring. Shared code
  earns a named kernel module by responsibility (frontier,
  classification, scheduling rules); a generic `utils` or
  `common` module is a smell that the responsibility has not
  been named yet.
- **Name modules for behaviour, not for file roles.** `app.py`,
  `service.py`, `main.py`, `models.py`, `utils.py` name a stock
  Python shape, not a responsibility, and become dumping
  grounds. Name the module after what it owns (`frontier/queue`,
  `graph/deposits`, `daemon/supervision`) and let the package
  express the layer. A module whose name would fit any project is
  a prompt to find the real responsibility.
- **Growth stays inside the owning module.** A second behaviour
  becomes a second submodule in the same package. A file past
  400 lines splits internally before it grows further.
- **Modules are independently testable.** Each module tests
  through its public surface with real adapters on temp dirs and
  loopback fixture servers. Needing a fake port or the full
  stack to test one rule means the seam is wrong (see Testing).
- **Contracts version additively.** Port shapes and ctx fields
  grow by addition. A breaking change is a migration step with
  its own ticket, never a drive-by edit.
- **Composition is the only wiring site.** Only the bootstrap
  module connects concrete adapters to ports and selects enabled
  slices from config. Everywhere else, code sees interfaces.

## Dependency injection

Dependencies are injected, never constructed or fetched globally:

- The bootstrap composition root is the only place concrete
  adapters are built and bound to ports. Slices and kernel
  modules receive ports through their entry points and
  constructors. Nothing downstream calls a factory, a registry
  lookup, or a module-level singleton to obtain a database, a
  browser, a fetcher, or a subprocess.
- Settings are loaded once by the config loader and injected as
  values. Kernel and slice code never reads environment
  variables or config files directly.
- Process spawning goes through the injected supervisor port, so
  slices cannot create untracked children even by accident.
- Tests bind real adapters in temp dirs through the same
  bootstrap path production uses (no fake ports, see Testing).
  If wiring a test needs a special construction path, the
  bootstrap seam is wrong.

## Layout

```text
src/walkcroc/
  kernel/        pure domain core and ports: frontier, graph,
                 extract, scheduler, config, paths, logging
  slices/        one package per behaviour, registry in slices/registry
  daemon/        policy, lifecycle, processes, api
  cli/           thin clients: stats, emails, tree, watch, stop, update
  bootstrap/     composition root sub-builders per slice family
tests/           acceptance harness and slice tests
```

Think in modules, never files. Plans, docs, and commit messages
name modules, not filenames. Every module stays under 400 lines;
growth splits inside the owning package, never across neighbours.

## Information sourcing

- Intel is a durable queue, not a walk phase: slices enqueue
  intel tasks into the frontier as they discover domains and
  orgs; intel slices drain it with their own pools. HTTP progress
  never waits on intel collectors.
- One owner per external system. clone mine owns all git
  cloning; intel slices use metadata APIs only and never clone.
  No external system is queried from two slices.
- All external queries go through the kernel intel cache
  (source plus query key, payload, fetched-at, per-source TTL in
  config). Repeat work hits cache, and cache use is recorded.
- Per-source request budgets from config are enforced by the
  supervisor port. Exhaustion leaves tasks queued durably; it
  never becomes silent failure or retry storms.
- Per-domain intel completion flags live in the frontier, so
  resumed and deepened domains run only missing collectors.

## Boundaries that must not move

- The daemon owns all state. CLI, watch TUI, web client, and
  cron keepalive are thin loopback API clients and never open the
  databases in daemon mode. The API binds `127.0.0.1:6799` by
  default (our port, not Downcroc's 8765).
- Slices never import each other. Cross-slice handoff is kernel
  data: frontier branch queue, graph deposits, failure records.
- Slices never spawn raw subprocesses. All spawning goes through
  the process supervisor port, every child registered by role and
  process group.
- Deposit rules (junk, generic, seed scoping) live once in the
  kernel deposit port. Slices do not reimplement them.
- Credentials and tokens never reach logs, events, API responses,
  or error messages.

## Slice contract

Each slice exposes one entry point, `collect(ctx)`, returning
counts only. The ctx carries graph deposit, frontier queue and
visited, seed set, config section, out-dir, stop event, failure
log, and the process supervisor port. Rules:

- `collect` never raises out of the slice. Failures are recorded
  per attempt with lane, ids, attempt, error class, and detail.
- Registration is one table (`slices/registry`) plus one config
  flag. Adding a behaviour (for example a maps slice) touches its
  own package, the registry, and its config section. Nothing else.
- Contracts are versioned and additive. Fields grow; meanings
  never silently change.

## Crash resistance

Built to be crashed and to resume exactly where it stopped:

- State is written at deposit granularity: branch queue per
  enqueue, visited per page, graph per edge, result records per
  page with fsync, checkpoint after every lane and slice.
- The deep slice writes visited rows as it walks. The clone slice
  keeps a mined-repos ledger. A restart never redoes finished
  work beyond one in-flight page, whose deposits are idempotent
  by node identity.
- Wake-up protocol: acquire the instance lock with stale-pid
  detection, load and validate config, open databases, requeue
  partial domains first (their recorded branches head the queue),
  resume the prioritised pending set.
- Shutdown drains in order: stop accepting cycles, signal slices
  to finish the current page, supervisor terminates every
  registered process group (TERM, grace, KILL survivors), verifies
  all dead and reaped with an orphan scan, then checkpoint,
  release lock, clear token, exit. The daemon never exits leaving
  browser or git children behind.

## Failure handling

One taxonomy, applied uniformly:

- Transient fetch failures: retry with backoff, then record.
- Dead browser process: supervisor respawns, walk retried once,
  repeated crashes mark the slice degraded while others continue.
- Dead targets (unknown host, bad certificates, persistent 4xx):
  record, skip, revisit in a later cycle.
- Invalid config reload: reject wholesale, keep last-good config.
- Disk full: stop slices, checkpoint, exit with a structured event.

## Configuration power and reload

- One TOML config file in the XDG config dir. Pydantic schema with
  unknown keys forbidden. Atomic 0600 writes. First run writes
  defaults.
- One section per slice plus daemon, crawl, retention sections.
  Code provides defaults; user overrides in the config dir always
  win with no code change. Slice declarations (limits, patterns,
  endpoints) live in TOML, not hardcoded tables.
- A config watcher hot-reloads non-restart fields live (caps,
  delays, toggles, worker counts). Restart-required fields are
  marked in the schema and say so. Failed reloads keep last-good.
- Kernel schemas (frontier tables including the branch queue,
  graph nodes and edges) are versioned in the schema_meta table
  and evolve only through migrations with backups.

## Logging and assessment

- One structured JSONL event log per data dir (`event.name` plus
  fields). Slice failures are events with lane, ids, attempt,
  error class, detail, and traceback on unexpected failures.
- `stats`, `emails`, `tree`, and `watch` render state from the
  event log, frontier, and graph through the API or direct reads.
  Assessment never needs raw SQL. If an operator cannot see it
  through the CLI, the CLI is the bug.

## Graph quality

- The deposit port classifies every email at write time with one
  rule (junk, generic, placeholder, freemail, personal,
  third-party). Unclassified deposits are a bug, not a state.
- Person identity is clustered canonically: same email means
  same person, name-plus-domain and cross-platform handle links
  are scored candidates, reorg promotes merges and keeps
  superseded nodes as redirects.
- Every edge carries provenance, first/last seen, seen count,
  confidence tier, and status. Confidence tiers, highest first:
  published on the company site, registry maintainer, commit
  header, HN mention.
- Entity shapes are validated at deposit. Invalid deposits are
  rejected with a structured failure record, never stored
  half-formed.
- Reorganisation publishes quality gates that stats and watch
  render: kind distribution with zero unclassified, cluster
  counts and pending candidates, orphan rates, source-quality
  histogram, and per-company person rollups.
- Provenance is append-only per edge (source, seen at, slice);
  summarised edges never truncate the evidence list.
- Suppression is permanent and global: suppressed addresses and
  domains are checked at deposit in every slice and exported
  with every lead list.
- A send-ready view (personal, active, maintainer confidence or
  better, not suppressed) is rebuilt in reorg and rendered
  directly by the CLI.
- Works-at and email edges carry validity windows; superseded
  history is kept, never rewritten.
- Company enrichment (size band, location, founded year, role
  signals) is stored with provenance and feeds scheduler
  prioritisation, so on-spec small western startups outrank
  large high-degree companies.
- Schema changes follow the migrator discipline: expand beside
  the old shape, backfill, contract in a follow-up, always backed
  up first.

## Migration discipline

- A fix or feature that changes stored shapes ships its
  migration and backfill in the same ticket. Existing user data
  migrates in place; anything recoverable is recovered, and
  unrecoverable fields get an explicit default plus a counted
  structured event, never silent loss.
- The daemon runs pending migrations at service start, before
  accepting work. Failure refuses startup with the last-good
  backup intact and one structured event.
- Migrations snapshot first, log before/after counts, and are
  idempotent. The backup is retained until the next successful
  cycle completes.
- Migrators are tested against old-shape fixture copies,
  including deliberately damaged rows, before shipping.
- Backward compatibility is logical as well as structural:
  public surfaces (ctx fields, result shapes, API endpoints,
  CLI verbs and flags, stats fields) evolve additively only.
  Breaking changes are versioned migrations with a deprecation
  window, never silent removals or redefinitions.
- Config carries a schema version and migrates forward on load:
  old files keep working with new keys defaulted. New features
  ship backwards compatible, not default-off: an old config that
  never mentions the feature keeps working, and the feature may be
  on by default when its behaviour is additive and bounded;
  turning it off is an operator choice in config, not a rollout
  requirement. Compatibility protects user data and config, not
  incorrect behaviour from earlier releases: bug fixes may change
  observable behaviour where the old behaviour was wrong,
  provided data is backfilled and the change is called out.

## Testing

- Tee every test and linter run to a file (one chained run, full
  output captured, for example under `/tmp/walkcroc/<run>.log`)
  and read that file for failures. Never rerun a suite just to
  see a traceback: grep the captured file instead.
- No fake ports. Ports are production wiring seams, never test
  doubles. A fake port teaches a slice to assume its contract
  works; real adapters prove it.
- Tests use real adapters: temp database files, loopback fixture
  servers for external web, DNS, registries, GitHub, and places
  endpoints, real local git repos for the clone slice.
- The acceptance harness is the gate: one fixture site driven
  through a full cycle (pass 1, budget cut to partial, deepen,
  browser drain mini-walk, clone header find, one forced failure
  with both attempts logged), asserting emails, branches, and
  failures. It runs against this tree alone.
- Never mock kernel internals. Isolate HOME and XDG dirs so tests
  never touch real config, databases, or logs.

## Tooling

- uv for every Python command. Add and remove packages with uv;
  never hand-edit dependency tables or the lockfile.
- Ruff runs brutal by design: project config in `pyproject.toml`
  selects a wide rule set (errors, pyflakes, isort, pyupgrade,
  bugbear, simplify, returns, security, comprehensions, pytest
  style, async rules) at formatter line length 88. Wider rules
  pass by fixing code. There is no noqa in this codebase: it is
  an easy way out that teaches code to stop explaining itself.
  If a rule fires, restructure the code until it does not (use
  the library whose API the rule allows, split the function,
  narrow the scope). The only suppressions permitted are
  per-file ignores in project config where a rule is wrong by
  design, scoped to tests (assert usage and fixed-argv fixture
  subprocesses), each justified in the config comment.
- Versions only move forward. walkcroc ships at 1.0.0; every
  release after that is an upgrade with migration discipline.
- Mypy is strict everywhere, including copied kernel modules:
  `disallow_untyped_defs` is on for the whole package with no
  relaxed overrides. Legacy code gets annotated as it lands
  here, never copied in untyped under a relaxation. No
  `type: ignore` without same-line justification, same rule as
  Ruff suppressions. The gate is the same single chain as Ruff:
  fix pass, then check once, in `uv run` form.
- After a change, in order: `uv run ruff check --fix .`,
  `uv run ruff format .`, `uv run ruff check .`,
  `uv run ruff format --check .`. Do not run plain check twice.
- Fast integrity checks: `uv lock --check` and compileall over src.
- Keep machine limits in config, not code: worker counts derive
  from the RAM budget and core count, page and drain caps live in
  slice sections, and no limit is hardcoded in a slice.

## Code style

- Few comments. No TODO or FIXME. Code and names carry the intent.
- Commenting follows kernel chapter 8, adapted to Python:
  never explain how the code works in a comment; write the code
  so the working is obvious, and fix the code instead of
  annotating unclear code. Comments say what the code does and
  why, placed at the head of the module or function (docstring
  in Python), not inside function bodies. Comments inside a body
  are only small notes or warnings about something clever,
  ugly, or constrained for a non-obvious reason. If a function
  needs sectional comments to be followed, split the function.
  No boilerplate docstrings that restate the signature.
  Mechanics follow PEP 8: complete sentences, capitalised first
  word, space after the hash, inline comments separated by two
  spaces, lines kept to 72 characters. A comment that
  contradicts the code is worse than none: update or delete it
  in the same change. Historical rationale belongs in commits
  and proposal docs, not in code archaeology.
- No em-dashes in code, output, docs, or commits.
- One responsibility per file. Split by responsibility at 400
  lines, inside the owning package.
- Diagnostics through the event logger, never print, in daemon
  code paths.
- Commits use Linux kernel format, spelled out:
  - Subject: `component: imperative summary`, at most 72
    characters, no trailing period. Component is the module
    path (kernel, slices/name, daemon, cli).
  - Blank line, then body wrapped at 72 columns: why the change
    is needed first, then what changed and how. Wrap for a
    dumb 80-column terminal, not for your editor.
  - Trailers last: `Signed-off-by:` for Logisite on every
    commit. No emoji, no AI boilerplate, no generated-by text.
  - Exactly one commit per ticket, after live checks (ticket
    01's supporting docs and dependency commits before it were
    the last exception; from here a ticket lands as one commit
    touching only its scope). Amend only
    unpushed commits; pushed history is never rewritten
    silently.

## Migration order

1. Acceptance harness against a loopback fixture (record
   expected behaviour).
2. Kernel modules with contents unchanged; old import paths
   shimmed during transition.
3. Registry, bootstrap, and ctx contract skeleton.
4. Slices in order: dns intel (pilot), registries, hn intel,
   graphwalk, clone mine, browser walk, http walk last.
5. Orchestrator collapses to the registry loop over the ctx.
6. Daemon milestone: lifecycle, supervisor, loopback API, CLI as
   thin client, cron keepalive against the health endpoint.
7. Desired-state reconciliation: specs in desired/*.toml, dual
   execution modes selected at startup for A/B comparison.
