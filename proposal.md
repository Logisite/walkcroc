# Proposal: vertical-slice rewrite of WalkCroc

Status: proposal, not yet scheduled. This document is intentionally
not exhaustive: it fixes direction and contracts, not every module
boundary. Endpoint shapes, config key names, and per-slice splits
get decided per ticket during the migration, and this file updates
when they do.
Scope: build a new standalone lowercase `walkcroc` project as a
sibling of Downcroc under `projects/eff/walkcroc`, structured as
self-contained vertical slices over a small shared kernel, so new
scrape behaviours (for example a Google Maps path) can be added as
one new slice without touching the engine, the orchestrator, or the
CLI beyond one registry line and one config flag. The deployed
`leadcrawler` package in this repo keeps running production
untouched until cutover criteria are met.

This mirrors the architecture discipline already used in Downcroc
(`contributing/ai-agents.md`): vertical slices, shared primitives in
their layer, composition root wiring, files under 400 lines, few
comments, no em-dashes, structured failure logging.

## 1. Why rewrite

The current layout is horizontal: `fetch/`, `parse/`, `intel/`,
`engine/`, `store/`, `cli/`. Knowledge of every scrape lane lives in
the orchestrator:

- `engine/engine` (`Crawler.crawl_domain`, `_run_intel`) knows
  about sitemaps, robots, the priority heap, browser queueing, and
  five intel collectors.
- `engine/mega` (`MegaCrawler.run_cycle`) knows about HTTP pass 1,
  deepen pass, browser drain, clone lane, and deep lane, in that
  order, with the ordering itself carrying business rules.
- `intel/github`, `intel/registries`, `intel/dns`,
  `intel/hn`, `intel/graphwalk` are already slice-shaped
  collectors, but the engine imports and wires them by name in two
  places, and deposit scoping is implemented per collector instead
  of once at the port.

Symptoms this produces, all observed in production use:

- Adding a scrape source means editing engine, mega, CLI flags, and
  config in agreement. Forgetting one site fails silently.
- Lane ordering bugs (browser drain starved behind deepen) are
  invisible in the code structure; the fix was reordering blocks in
  `run_cycle`.
- `cli/console` grew to 662 lines holding ten unrelated commands
  before being split. The same god-module pressure applies to
  `engine` (about 430 lines) and `mega` (about 480 lines).
- A slice like Google Maps has nowhere to live. It would be smeared
  across intel (discovery), engine (scheduling), and mega (lane
  ordering) from day one.

## 2. Goals and non-goals

Goals:

1. One wiring table (`slices/registry`) lists every way WalkCroc
   can scrape. Reading one file answers "what can it scrape today?"
2. Adding a scrape behaviour is: new `slices/<name>/` package, one
   registry line, one config flag, tests. No edits to kernel,
   orchestrator, or CLI.
3. Removing a scrape behaviour is deleting its package and its
   registry line.
4. Kernel stays small and shared: frontier (branches, visited),
   graph store, extraction and classification, scheduler (scoping,
   prioritisation, reorganisation), fetcher, robots, generic
   localpart data.
5. CLI standardisation falls out of the registry: `stats`, `emails`,
   `tree`, and `watch` read kernel and slice state through the same
   ports slices write. No per-lane special casing in the entry point.
6. Behaviour is pinned before the move by a black-box acceptance
   harness, so each migration step is provably equivalent.

Non-goals:

- No change to crawl behaviour, output formats, graph schema, or
  frontier semantics during the move. Refactor first, features after.
- No new dependencies. Stdlib plus the current set only.
- No rename of the deployed package or the CLI verbs users already
  script against (`mega`, `stats`, `emails`, `tree`, `watch`,
  `stop`, `update`).
- The single-file build remains a generated artifact, regenerated
  last from the new tree.

## 3. Target layout

```text
src/leadcrawler/
  kernel/
    frontier       branch queue, visited, domain status (done/partial/failed)
    graphdb        nodes and edges with provenance
    extract        page extraction and email classification
    fetcher        httpx fetch with retries and robot handling
    robots         robots.txt cache and crawl-delay
    scheduler      seed scoping, domain prioritisation, reorganisation,
                      junk and asset filters
    generic_localparts.txt
  slices/
    registry       name -> entry point, enabled by config
    http_walk/
      __init__     collect(ctx) entry point only
      seeds        homepage, sitemap cap, Common Crawl fallback
      walk         priority heap loop over the branch queue
      deepen       reopen yielding domains, deeper rewalk
    browser_walk/
      __init__     collect(ctx) entry point only
      pool         fork worker pool, one Camoufox device per process
      render       page render and email extraction
      deep         whole-site browser BFS and drain mini-walks
      queue        backlog selection, asset and dead-entry filtering
    clone_mine/
      __init__     collect(ctx) entry point only
      clone        full clone, unshallow, cleanup under out-dir
      commits      git log author mining, seed-scoped
      headers      file header and comment sweep, placeholder-filtered
    dns_intel/
      __init__     collect(ctx) entry point only
      dmarc        DMARC report addresses and mail hosts from DNS
    registries/
      __init__     collect(ctx) entry point only
      npm          npm maintainer deposits, seed-scoped
      pypi         PyPI project deposits, seed-scoped
    hn_intel/
      __init__     collect(ctx) entry point only
      search       HN comments by domain, deposits with author accounts
    graphwalk/
      __init__     collect(ctx) entry point only
      expand       relationship hints: orgs, people, domains
    gmaps/            future slice, same contract, zero kernel edits
      __init__     collect(ctx) entry point only
      discover     places queries, candidate domains
      extract      names, websites, phones from results
      deposit      graph edges with provenance
  cli/
    console        thin entry point: dispatch and subcommand registry
    stats          stats, emails, tree (assessment without raw SQL)
    ops            stop (TERM then SIGKILL escalation), update
    run            crawl and mega runners
    tools          registry, discover, explain
    watch          live curses view, sliced by behaviour
  bootstrap        composition root: config -> enabled slices -> ctx
  engine           thin orchestrator: registry loop + checkpoint
```

Notes on the shape:

- `cli/` keeps the split already landed (stats, ops, run, tools,
  watch). The rewrite does not touch it except imports.
- `engine` at package root replaces `engine/engine` plus
  `engine/mega`. Target size: about 100 lines. It builds the
  context, iterates enabled slices in registry order, checkpoints.
- `kernel/` names the current `store/`, `parse/`, `fetch/`, and the
  scheduler half of `engine/`. No behaviour changes during the move;
  files keep their contents, only their imports move.

## Parallel build: new walkcroc project

The rewrite lands as its own standalone project, `walkcroc`
(all lowercase), as a sister to Downcroc under `projects/eff/`:

```text
projects/eff/
  downcroc/            existing patterns source (daemon, CLI, config)
  walkcroc/            NEW standalone project (own pyproject, own git)
    pyproject.toml
    src/walkcroc/
      kernel/          frontier, graphdb, extract, fetcher, robots,
                       scheduler, generic_localparts.txt
      slices/          registry plus one package per behaviour
      cli/             thin entry point and command modules
      daemon/          service lifecycle and loopback API (target state)
      bootstrap     composition root
    tests/             acceptance harness and slice tests
    proposal.md        this document
```

Section 3 above describes the inside of `walkcroc/`, not an
in-place restructure of the deployed package. The current repo
(`internship/tools/crawler`, published as Logisite/walkcroc) keeps
running `leadcrawler` on the VM untouched until cutover. At
cutover, the contents of `projects/eff/walkcroc` become the repo
source of truth and the legacy single-file `leadcrawler` is
retired in favour of a generated `walkcroc`.

Coexistence rules:

- `walkcroc` develops against its own out-dir (local temp dirs in
  tests, `~/hacks/walkcroc-data-test` on the VM for canary runs).
  It never writes to the production `crawl-output` until cutover.
- Kernel schemas migrate at cutover, once, behind a tested
  migrator and a pre-cutover database backup. Rollback at
  cutover is restoring that backup and relaunching
  `leadcrawler`. After cutover, schema evolution uses normal
  migrations (ADR-0004).
- The acceptance harness runs against `leadcrawler` first to record
  expected behaviour, then against each `walkcroc` slice as it
  lands. A slice is done when the harness passes through it.
- CLI verbs keep their names at cutover (`stats`, `emails`, `tree`,
  `watch`, `stop`, `update`, plus the mega entry point) so scripts,
  cron keepalive, and operator habit carry over unchanged. Internal
  renames (mega becoming a registry loop) stay invisible.
- Rollback at any point before cutover is deleting `walkcroc/`.
  Rollback after cutover is relaunching the `leadcrawler` command,
  which remains in the tree until the daemon milestone settles.

Cutover criteria, all must hold:

- Acceptance harness green on `walkcroc` for every slice that
  `leadcrawler` ships today.
- One full canary cycle on the VM against a copy of production
  data in the test out-dir: same frontier counts, graph kinds, and
  failure records within noise.
- `update --check` can land `walkcroc` builds, and `stop` works
  against the new walker pidfile.
- The cron keepalive switches its launch line to `walkcroc` in the
  same deploy that cuts over, with the old line kept in a comment
  for one rollback step.

## Hexagonal boundaries

Vertical slices cut the features. Hexagonal ports cut the
dependencies. The two compose: slices are vertical, ports are the
horizontal seams they all share, and everything depends inward.

```text
driving adapters (inbound)          driven ports (outbound)
  CLI commands                        DepositPort   graph edges
  daemon API                          FrontierPort  branch queue, visited
  cron keepalive health check         FetchPort     http fetch, robots
        |                             FailurePort   failures.jsonl / events
        v                                   ^
  slices (one collect port each)            |
        |___________________________________|
              kernel domain core
        scheduler rules, classification, generic data,
        frontier and graph semantics (pure, no I/O)
```

- **Kernel core** holds the domain rules with no I/O: seed scoping,
  prioritisation, reorganisation, junk/generic/asset filtering,
  classification, branch queue semantics. Pure and testable without
  a database, a browser, or a network.
- **Driven ports** are the outbound interfaces the core and slices
  depend on: graph deposit, frontier storage, fetcher, failure log.
  Adapters implement them against SQLite, httpx, or files. Ports
  are production wiring seams, never test doubles: tests run the
  real adapters (temp database files, loopback fixture servers).
  A fake port teaches a slice to assume its contract works; real
  adapters prove it. This is stricter than the Downcroc rule,
  which fakes only external systems.
- **Driving adapters** call inward: CLI commands, the daemon API,
  the keepalive health check, and each slice's `collect` entry
  point. A slice is a driving adapter for its behaviour and a
  client of the driven ports. It constructs nothing itself.
- **Composition root** is a module, not a script: it reads config
  sections, builds kernel adapters, wires enabled slices to the
  ports, and hands the assembled context to the orchestrator.
  Swapping an adapter (in-memory graph for tests, Camoufox pool
  for browser) is a wiring change in one module.

## Vertical hexagonal architecture

The two structures compose. Vertical slices own features end to
end. Hexagonal ports own the dependency rules. The kernel core
sits in the middle, slices wrap around it as driving adapters,
and every external system enters through a driven adapter.

```text
driving adapters:   cli commands | daemon api | cron keepalive
                              |
                              v
  slices:  http_walk | browser_walk | clone_mine | dns | gmaps
                              |
                              v
  kernel core: frontier semantics, graph semantics,
               scheduler rules, classification, policy
                              ^
                              |
driven adapters:   sqlite store | httpx fetcher | camoufox pool
                   git subprocess | dns client | places client
```

| Slice | Driving port | Driven ports used | Adapters it owns |
|---|---|---|---|
| http_walk | `collect` | frontier queue, deposit, fetch | sitemap and Common Crawl seed clients |
| browser_walk | `collect` | deposit, failure log, process supervisor | Camoufox pool |
| clone_mine | `collect` | deposit, process supervisor | git clone and log readers |
| dns_intel | `collect` | deposit | DNS TXT client |
| registries | `collect` | deposit | npm and PyPI clients |
| hn_intel | `collect` | deposit | HN search client |
| graphwalk | `collect` | graph read, frontier write | none (kernel only) |
| gmaps | `collect` | deposit, failure log | places client |

Rules that keep the two structures from collapsing into each
other:

- Slices depend on kernel ports, never on kernel adapters and
  never on other slices.
- Adapters depend on ports, never on slices. Swapping the
  Camoufox pool for a headless runtime is an adapter change
  inside browser_walk; the slice contract and kernel core do
  not move.
- The kernel core depends on nothing outbound. Its rules
  (scoping, prioritisation, reorganisation, classification) are
  pure functions over plain data, testable directly with no
  adapters involved at all.
- The composition root is the only place adapters meet ports.
  Everywhere else, code sees interfaces.

#### Modularity rules

- The module is the unit of change. A slice package or a kernel
  submodule exposes one public surface (its entry point and
  declared ports) and keeps everything else private. Other
  modules import surfaces, never internals.
- Modules replace independently: swap a driven adapter without
  touching its slice, swap a slice without touching the kernel,
  swap the host (daemon or direct) without touching either.
- Contracts are versioned and additive. The ctx shape and
  SliceResult grow fields; they never silently change meaning,
  so a slice written against an older contract keeps working
  until its own ticket revisits it.
- Growth happens inside modules, not between them. A slice that
  needs a second behaviour gains a second submodule in its own
  package, not a tendril into a neighbour.
- Every module stays under the 400-line budget per file and is
  testable in isolation through its public surface, with real
  adapters on temp dirs. If a module seems to need a fake port,
  the seam is in the wrong place.

## Graph schema v2 and quality gates

The current graph is nodes (kind, label, props) plus edges (src,
dst, rel, source, ts) with classification stored as a freeform
prop. Production symptoms that motivate v2, all observed:

- Kind is written inconsistently per lane, so unclassified
  deposits pile up between reorganisations (756 at last count)
  and kind counts only mean something right after a reorg.
- Person identity fragments across commit names, GitHub logins,
  HN accounts, and email localparts, with person counts swinging
  wildly under pruning (12,973 to 21 to 109 in one week).
- Companies are not entities, so rollups get re-derived from
  email domains on every ask, and works-at edges barely exist.
- Edges carry no confidence or recency: a founder address on the
  company contact page and a name scraped from a blog comment
  are indistinguishable, as are seen-once and seen-twenty-times.
- Props are unvalidated JSON, so deposit bugs degrade quality
  silently (the `pm.me` freemail misclassification is one case).

### Entities

| Entity | Key fields | Notes |
|---|---|---|
| Person | cluster id, display name, confidence | One human, many identifiers |
| EmailAddress | address, kind, kind rule id, first/last seen, seen count | Kind assigned at deposit, never unclassified |
| Domain | registrable domain | Company grouping key |
| Company | domain link, enrichment status | Materialised by reorg |
| Repo | owner/name | Unchanged |
| Account | platform plus handle | Feeds person clusters |

### Edges

Every edge gains attributes beside provenance source and
timestamp: first/last seen, seen count, confidence tier
(published on company site, then registry maintainer, then
commit header, then HN mention), and status (active,
superseded). Candidate identity links (`same_as_candidate` with
a score) sit beside confirmed merges until reorg promotes them.

### Identity resolution

Deterministic rules only, evaluated in reorg:

1. Same email address: same cluster, always.
2. Same display name plus same email domain: merge candidate.
3. GitHub login matching a person attached to the same repo
   org: candidate.
4. HN username matching a name on a deposit from the same
   domain: candidate.
5. Reorg promotes candidates over threshold, records the merge,
   and keeps superseded person nodes as redirects so history
   survives.

Works-at edges are derived in reorg: a person whose email
domain equals a company domain gets a works-at edge at the
confidence tier of that email.

### Classification at deposit, once

The kernel deposit port classifies every email at write time
(junk, generic, placeholder, freemail including `pm.me`,
personal on-seed, third-party) with the same rule on every lane.
No unclassified pile can form. Entity shapes are validated by
Pydantic models in the kernel at deposit; invalid deposits are
rejected with a structured failure record instead of silently
degrading the graph. Reorg reclassifies only when rules change,
and records kind changes as events.

### Quality gates in reorganisation

Rendered by `stats` and `watch`, never by querying raw tables:

- Kind distribution and unclassified count (target zero)
- Person cluster count, pending candidates, orphan rates
- Source quality histogram: personal emails per confidence tier
- Per-company person rollups from a materialised view rebuilt
  during reorg

### Provenance, suppression, and the send-ready view

Multi-provenance: edge uniqueness today keeps only the first
source per pair, silently discarding later sightings. V2 keeps
an append-only provenance table (edge, source URL, seen at,
slice) beside the summarised edge, so confidence tiers rest on
the full evidence list and seen counts stay honest.

Suppression registry: one kernel table for addresses and
domains that must never be mailed, fed by downstream bounce
signals, published no-contact signals, and operator entries.
Checked at deposit in every slice and exported with every lead
list, so a suppressed address cannot re-enter through another
slice.

Send-ready view: a materialised, reorg-rebuilt view of personal
addresses at maintainer confidence or better, active status,
not suppressed, optimally filtered by company attributes when
enrichment exists. This is the list an operator works down at
a fixed daily send rate; the CLI renders it directly.

Also part of v2 (nothing is written yet, so version labels are
about the design, not shipped increments): temporal validity
windows on works-at and email edges (superseded, never
deleted), and company enrichment (size band, location, founded
year, role signals with provenance) feeding scheduler
prioritisation so small western startups outrank large
high-degree companies. Sequencing inside the migration may
land these after the core entities, but they are v2 design,
not a later version.

### Migration

Expand first: new tables and columns beside the old, backfilled
by a one-time reorg-style pass over existing data. The cutover
migrator (ADR-0004) then promotes v2 to the only shape and the
freeform props reliance is deleted. Rollback before cutover is
ignoring the new tables; after cutover it is the backup restore
the migrator already requires.

Migration discipline, applying to every future fix and feature,
not just the v2 cutover:

- A change that alters stored shapes ships with its migration
  and backfill in the same ticket. Existing user data migrates
  in place; nothing is dropped that a backfill could recover.
  Unrecoverable fields get an explicit default plus a counted
  structured event, never silent loss.
- The daemon runs pending migrations at service start, before
  accepting any work, the way Downcroc runs upgrade-head at
  startup. A failed migration refuses startup with the last-good
  backup intact and one structured failure event.
- Every migration first snapshots the data dir (retained until
  the next successful cycle), logs before/after counts per
  affected table, and is idempotent: re-running it is a no-op.
- Offline reads tolerate pre-migration data during the
  transition window, or refuse with a clear message naming the
  pending migration. They never guess at old shapes.
- Migrators are tested against copies of old-shape fixtures,
  including deliberately damaged rows, before they ship.

Backward compatibility also applies to logic, not only data, so
future features and bug rewrites never strand existing users:

- Public surfaces evolve additively only: slice ctx fields,
  result shapes, API endpoints, CLI verbs and flags, and stats
  JSON fields are added, never removed or silently redefined.
  A breaking change is a versioned migration with its own
  ticket, changelog entry, and deprecation window.
- Config carries a schema version. The loader migrates older
  config files forward (renamed keys mapped, new keys
  defaulted) instead of rejecting them; unknown keys from a
  newer version are tolerated with a warning during the
  transition window, then rejected once stable, so downgrades
  degrade loudly instead of refusing to start.
- Feature additions ship default-off. Compatibility protects
  user data and config, not incorrect behaviour inherited from
  the prototype: bug fixes may change observable behaviour
  where the old behaviour was wrong, provided stored data is
  backfilled and the change is called out with old and new
  semantics side by side.
- Bug rewrites fix behaviour behind the same public surfaces.
  When a fix intentionally changes observable output (a
  corrected count, a renamed field), the change is additive
  where possible and never strands existing data or config.

## 4. The slice contract

Every slice exposes one entry point:

```python
def collect(ctx) -> SliceResult:
    """Run this slice for one cycle/domain scope. Never raises."""
```

`ctx` is built once per cycle by `bootstrap`:

| Field | Source | Purpose |
|---|---|---|
| `graph` | kernel graphdb | deposits with provenance |
| `frontier` | kernel frontier | branch queue, visited, domain status |
| `seeds` | full seed set for this cycle | scheduler scoping input |
| `config` | crawl config | caps, flags, delays |
| `out_dir` | crawl output dir | results files, failures.jsonl, clones |
| `stop` | threading.Event plus STOP file check | cooperative stop |
| `log_failure(lane, rec)` | kernel helper | structured failure record |

`SliceResult` carries counts only (`pages`, `emails`, `errors`,
`skipped`). The orchestrator sums them into cycle stats. Slices
return data; only the orchestrator writes cycle summaries.

Rules:

1. A slice never imports another slice. Cross-slice needs go through
   kernel data: http_walk writes queued URLs to the frontier,
   browser_walk drains them. graphwalk reads graph edges and writes
   hints as new seeds. The queue and the graph are the conversation.
2. A slice never raises out of `collect`. Failures are recorded per
   attempt in `failures.jsonl` (lane, domain, url, attempt, error)
   and counted in the result.
3. Deposit scoping happens once, at the port: the context exposes a
   `deposit_email(...)` helper that applies junk, generic, and
   seed-scope rules from the kernel scheduler. Collectors stop
   reimplementing `_on_seed` checks.
4. Every file stays under 400 lines. A slice that grows past one
   responsibility splits by sub-behaviour inside its own package.

## 5. How a new slice lands (worked example: gmaps)

1. Create `slices/gmaps/` with `discover`, `extract`,
   `deposit`, and `collect` in `__init__`.
2. Register it: one line in `slices/registry`
   (`"gmaps": gmaps.collect` plus its enable flag name).
3. Add the flag to config (`gmaps_enabled: bool = False`) and one CLI
   flag (`--with-gmaps`) that sets it. The existing `apply_args`
   pattern covers this.
4. Tests: stand up a loopback fixture server for the places
   source, drive `collect` against real temp graph and frontier
   adapters, assert deposits and failures.
5. Done. `stats`, `emails`, `tree`, and `watch` pick up gmaps
   deposits for free because they read the shared graph and frontier.

Effort estimate for a slice of gmaps size: one focused change, no
regression surface outside its own package.

## 6. Migration order (incremental, each step shippable)

Each step ends with: tests pass, single-file regenerated, pushed,
VM deployed via `update --restart`, stats compared before/after.
The walker is deployable at every step; there is no big-bang window.

1. **Acceptance harness first.** One fixture site served on
   loopback, driven through the real mega cycle: pass 1 finds a
   surface email, budget cut leaves a partial domain with queued
   branches, deepen finds the depth-3 email, browser drain
   mini-walks a JS page, clone mine finds a header email, one
   forced failure lands in `failures.jsonl` with both attempts.
   This pins current behaviour before anything moves.
2. **Kernel extraction.** Move frontier, graphdb, extract, fetcher,
   robots, scheduler into `kernel/` with contents unchanged. Old
   import paths keep working via thin re-export shims during the
   steps that follow.
3. **Skeleton.** Add `slices/registry`, `bootstrap`, the slice
   contract (`ctx`, `SliceResult`, deposit helper), and a no-op
   smoke slice. Orchestrator still calls the old engine path.
4. **Pilot: dns_intel.** Move the DNS collector behind the contract.
   Prove scoping, deposits, and failure recording through the port.
5. **registries, then hn_intel.** Same move, collectors keep their
   internal logic verbatim.
6. **graphwalk.** Its hints become a frontier write (new seeds)
   instead of a direct collect call from the engine.
7. **clone_mine.** Clone lane becomes a slice; the per-process memo
   and org list move into its config section.
8. **browser_walk.** Pool, render, deep, and queue selection move
   together. The parallel-browser machinery is already shaped as
   worker functions plus a parent deposit loop; it lands almost
   intact.
9. **http_walk last.** Seeds, walk loop, deepen move. The engine
   then collapses to the thin orchestrator over the registry.
10. **Delete the old layers.** Remove `engine/` and `intel/` and the
    re-export shims. Regenerate the single-file build from the new
    tree and smoke-test it (mega cycle, clone lane flags, stats,
    tree, watch snapshot).

Rollback at any step is `git revert` of that step plus
`update --restart`. The frontier and graph schemas do not change in
this rewrite, so rollback never touches data.

## 7. Testing strategy

- The acceptance harness from step 1 is the gate for every following
  step: same fixture, same expected emails, branches, and failures.
- Black-box where it matters: the harness drives the real cycle over
  loopback HTTP and a real temporary frontier/graph in a temp out
  dir. It does not mock kernel internals.
- Per-slice tests use real adapters throughout: real temp
  databases, loopback fixture servers for external web, DNS,
  registries HTTP, GitHub, and places endpoints, real local git
  repos for the clone slice. No mock objects at any port.
- Existing suites keep running throughout: generic-reject list test,
  scheduler scoping test, extraction tests.
- Manual verification per deploy: `stats` before/after (frontier
  counts, email kinds), one `tree` render, one `watch` snapshot,
  `failures.jsonl` growth explained by the cycle log.

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Behaviour drift during moves | Acceptance harness pins outputs before step 2; each step compares stats |
| Import cycles during transition | Re-export shims point old paths at kernel; slices import kernel only |
| Single-file build breaks on new layout | Generator updated in step 10 only; smoke-tested before push |
| VM deploy strat source of truth split | Repo tree and VM package both regenerate from `src/`; update path unchanged |
| Scope creep into features | Non-goals are explicit; gmaps/ is a worked example, not step 11 |

## 9. Success criteria

- `slices/registry` is the only place listing scrape behaviours.
- Adding a test slice requires no engine, CLI, or config edits
  beyond registry and flag.
- No file over 400 lines; no module imports another slice.
- Acceptance harness passes on the new tree with identical expected
  deposits, branches, and failures.
- VM walker runs the new layout with stats continuous across the
  cutover (same frontier and graph, no data migration).
- `update --check` on the VM reports the new HEAD; `watch` slices
  by behaviour unchanged.

## Full map from Downcroc

Surveyed from the Downcroc tree (config nested under
`runtime/config`, lifecycle under `runtime/service`, composition in
`core/bootstrap`, app assembly in `api`). Each row is the pattern
and its WalkCroc counterpart.

Downcroc is the mechanisms source, not the layout template.
WalkCroc keeps its own slice-first structure (kernel, slices, cli,
daemon, bootstrap) and Downcroc modules map onto it by
responsibility:

| Downcroc | WalkCroc |
|---|---|
| `runtime/config` (loader, schema, sections) | `kernel/config` |
| `runtime/paths` | `kernel/paths` |
| `runtime/logging` | `kernel/logging` (event log) |
| `runtime/service` lifecycle, lock, token, units, registry | `daemon/lifecycle`, `daemon/units`, `daemon/token`, `daemon/lock`, `daemon/registry` inside the daemon module |
| `api` app, auth, routes | `daemon/api` inside the daemon module |
| `cli` commands, client, design, docs, updater | `cli` (own commands, Downcroc design system adapted) |
| `core/bootstrap` sub-builders | `bootstrap` module sub-builders per slice family |
| `core` feature services | `slices/*` packages |
| `store` db, repositories, content | `kernel/store` |
| `mail` transports | driven adapters inside `slices/http_walk` and `slices/browser_walk` |
| `providers/declarations` | `slices/declarations` |
| `extensions` capabilities host | kernel ports (the capability surface slices consume) |
| `web` hosting and sessions | `daemon/web` later; curses watch fills the role until then |

### Configuration model

Downcroc: one TOML config file (`config.toml` in the XDG config
dir), loaded by `runtime/config/loader` into a Pydantic `Settings`
root composed of section packages (`sections/mail`, `sections/send`,
`sections/runtime`, plus connectivity and extension settings).
Rules worth copying:

- `extra="forbid"` on every section model: unknown keys are errors
  with the dotted field path in the message (`ConfigError(field=...)`)
- Atomic writes: temp file, fsync, `0o600` restrict, `os.replace`;
  `load_or_create` writes defaults on first run
- Restart-required fields are marked in the schema itself
  (`json_schema_extra=RESTART`), and a `spec` module derives ranges
  and types from the schema for docs and the config API, so docs
  cannot drift from validation

WalkCroc counterpart: `runtime/config` in the walkcroc project with
sections `daemon`, `crawl` (http pass caps), `browser` (workers,
drains), `clone`, `intel` toggles, `retention`, and one section per
slice. Same loader semantics: TOML in the XDG config dir, atomic
0600 writes, forbid unknown keys, restart-required marks on fields
like daemon host/port and slice enablement. The current flat
`CrawlConfig` dataclass and env overrides retire into this schema.

### Paths and state layout

Downcroc: a `Paths` dataclass over XDG config/data/state dirs;
`config.toml`, `templates/` under config; `logs/downcroc.jsonl`,
databases, and the content store under data; token, lock, and
service registry under state.

WalkCroc counterpart: `~/.config/walkcroc/config.toml`,
`~/.local/share/walkcroc/` holding the frontier and graph
databases, `logs/walkcroc.jsonl`, clones workdir, and results
stores; state dir holding the instance lock, `service.json`
registry, and `daemon.token`. This replaces the current single
out-dir-everything convention only at the daemon milestone;
direct-mode runs keep working against an out-dir.

### Daemon lifecycle

Downcroc: `runtime/service/lifecycle` runs uvicorn under a
`DaemonServer` subclass that captures SIGINT/SIGTERM into a list
instead of dying mid-request, checks the port is free, holds an
flock-based `InstanceLock` (pid written into the lock file),
publishes a `ServiceInfo` registry entry, and issues the bearer
token (`secrets.token_urlsafe(32)`, atomic write, owner-only).
`units` builds install plans (`Step`/`Plan` dataclasses) for
systemd, launchd, and Windows scheduled tasks, with the launcher
command and environment derived from XDG paths. Detached start
uses platform kwargs; stop is a client call against the API plus
process termination helpers in `runtime/service/process`.

WalkCroc counterpart, same shapes:

- `daemon/lifecycle` module: instance lock (flock plus pid),
  service registry file, token issue/read/clear, port check,
  signal capture into the stop event the slices already honour
- `daemon/units`: systemd user unit for Linux installs; on
  Cloud Shell (no systemd) the documented fallback stays the
  current `setsid` launch, and the cron keepalive health-checks
  `/api/health` instead of grepping process lists
- `serve` foreground today; `service start|stop|status` once the
  API exists. Stop semantics gain the daemon order below and keep
  the CLI SIGKILL escalation as outer fallback

### App assembly and lifespan order

Downcroc: `api/app.create_app(settings, paths, log, token)` builds
the FastAPI app; its lifespan calls `core/bootstrap.build`, which
assembles a `Services` dataclass through sub-builders
(foundation, inbound, transports, accounts, outbound, scheduling,
operations, support, failures), starts the event bus, the
extensions host pump, dispatcher, retention, config watcher,
backfill, and uploads, then logs `daemon.ready` with boot time.
Startup failures (migration or bootstrap) become one structured
`daemon.start_failed` event with reason, detail, and traceback
tail, never a raw traceback. Shutdown runs the exact reverse:
cancel pumps, stop services, close outbound sessions, stop
inbound workers, lock the vault, close the bus, close services.

WalkCroc counterpart: `daemon/app` lifespan builds kernel handles
(open frontier/graph, init schemas), builds the slice list from
config sections, starts the cycle scheduler loop, then yields.
Shutdown: stop accepting new cycles, signal slices, join drain
and deep workers, checkpoint frontier and graph, release lock,
clear token. Bootstrap failures follow the same structured-event
rule. A `Services`-style dataclass holds kernel handles plus
per-slice service objects built by sub-builders in the bootstrap
module, one per slice family.

### Auth and client shape

Downcroc: `api/auth` middleware checks the bearer token with
constant-time token reading from the token file, validates Host
against loopback aliases derived from `daemon.host:port`, and
validates Origin for browser calls. Only `/api/health`, the OAuth
callback, and static web routes are public. The web UI gets a
session only through a handoff endpoint that itself requires the
bearer token, and sessions carry their own CSRF header.
`cli/client` is a thin httpx wrapper: token read from the state
dir, per-call timeout budgets, `get/post/patch/delete` helpers,
and a `running()` check on the service registry before calling.

WalkCroc counterpart: same middleware shape (bearer plus
Host/Origin allowlist, loopback bind only, health public), same
client module shape for CLI commands. `watch` polls a state
snapshot endpoint (worker groups, recent events, failures) at
1s intervals. Direct-read fallback stays for offline out-dirs.

### Declarations instead of code tables

Downcroc: mail providers are TOML declarations under
`providers/declarations` (gmail, microsoft, generic, app-password
variants), loaded at runtime with user overrides from the config
dir, so a new provider is a data file, not a code change.

WalkCroc counterpart: slice declarations as TOML under
`slices/declarations` (name, enable flag, default caps, priority
patterns, endpoint templates). The registry loads declarations
and binds them to slice entry points; user config can disable or
retune a slice by editing its declaration override. This is also
where the generic localpart list moves long-term: a data file
already, now versioned with the slice that consumes it.

### Extensions and capabilities

Downcroc: an extensions host (`extensions/build`, broker plus pump
task) exposes capability modules (accounts, batch, mail, network,
state, system, transport, inspection) to plugins through an API
router, started and stopped with the daemon lifespan.

WalkCroc counterpart: slices are the plugins. Their capabilities
(read graph, enqueue frontier URLs, deposit emails, log failures)
are the driven ports from the hexagonal section. The daemon
target can later expose the same capability inspection endpoints
so a new slice can be developed against the API contract alone.

### Logging and retention services

Downcroc: `EventLogger` structured events to one JSONL file
(`log.info("event.name", field=value)`), request-log middleware on
the API, and long-running services for retention (body/metadata
pruning with archive-first semantics), backfill, uploads, and a
config watcher that hot-reloads non-restart fields.

WalkCroc counterpart: one JSONL event log under the data dir
(cycle start/finish, slice results, deposit counts, structured
failures with lane, ids, attempt, error class, detail, traceback),
retention service for clones (already deleted post-mine),
results rotation, and abandoned partial-branch expiry, config
watcher for non-restart fields (caps, toggles). `failures.jsonl`
merges into the event stream as filtered views, keeping the
per-attempt records already proven in production.

### Bootstrap and testing discipline

Downcroc: `core/bootstrap/build` opens the foundation (policy,
presence, DB sessions, repos) then builds inbound, transports,
accounts, outbound, and scheduling in dependency order.
Acceptance tests are black-box over real HTTP, storage, and logs;
only external SMTP/IMAP/OAuth are faked. Tests isolate HOME and
XDG dirs so they never touch real config, database, vault, or
logs.

WalkCroc counterpart: bootstrap sub-builders per slice family
(foundation, http, browser, clone, intel, scheduling), the
acceptance harness from the migration plan driving the real
daemon HTTP surface once it exists, external services replaced
by loopback fixture servers (never fake ports), isolated XDG
homes in tests.

## Daemon target state

End state, following the Downcroc shape: WalkCroc becomes an
always-on local daemon that owns all crawl state, with the CLI,
watch view, and tree viewer as loopback HTTP clients.

- `walkcroc serve` runs the mega loop in-process: bootstrap builds
  kernel handles (frontier, graph) and the enabled slice list once,
  cycles run back to back with checkpointing between lanes.
- Lifecycle lives in one module: single-instance lock file,
  `service.json` (pid, port, token path, started_at), start, stop,
  signal handling. SIGTERM drains the current page and lane step,
  checkpoints, and exits. The existing `stop` CLI escalation
  (TERM, grace, SIGKILL process group) remains the outer fallback.
- Process orchestration is a first-class daemon submodule
  (`daemon/processes`), because WalkCroc is a multi-process
  orchestrator, not a single-loop daemon: browser pool workers
  with their Camoufox grandchildren, git clone subprocesses, and
  future per-slice worker processes all live under it. Rules:
  - Slices never spawn raw subprocesses. All spawning goes
    through the supervisor port on ctx, so every child is
    registered with role (browser-worker, git-clone, slice-worker),
    owning slice, pid, process group, and start time. Each child
    gets its own process group, so killing its group takes its
    whole tree (Camoufox content processes included) without
    touching the daemon group.
  - The supervisor health-checks registered children. A crashed
    browser worker is respawned and its walk retried once (the
    behaviour already proven in production); repeated crashes
    mark the slice degraded in stats and events while other
    slices keep running.
  - Shutdown drains in order: stop accepting new cycles, signal
    slices to finish the current page, supervisor stop-all
    (TERM each process group, grace wait, KILL survivors, verify
    every registered pid dead and reaped, scan for orphan
    grandchildren), and only then checkpoint databases, release
    the lock, clear the token, and exit. The daemon never exits
    leaving browsers or git children behind, which is the failure
    the current CLI SIGKILL escalation exists to cover.
  - Accounting is visible: per-role process counts and RSS feed
    watch and stats, and worker caps derive from the configured
    RAM budget and core count instead of fixed guesses.
- Placement rule: the kernel stays a sibling of the daemon
  module, not nested under it. The daemon is the host (lifecycle,
  API, supervision); the kernel is the host-free domain core.
  Nesting kernel under daemon would couple every consumer
  (direct-mode CLI offline reads, slice tests, the acceptance
  harness) to host lifecycle concepts for no benefit, and it
  would invert the hexagonal dependency direction. The daemon
  module carries its own small pure core instead:
  `daemon/policy` holds the supervision, shutdown-ordering, and
  config-reload rules as pure functions, while
  `daemon/lifecycle`, `daemon/processes`, and `daemon/api` are
  the mechanics adapters around them. This mirrors Downcroc,
  where `core` sits beside `runtime/service`, never inside it.
- Crash resistance is a contract, not a hope. Resume state is
  written at deposit granularity today (branch queue per enqueue,
  visited per page, graph per edge, drain and deep records per
  page with fsync, checkpoint after every lane) and the rewrite
  completes it per slice: the deep slice writes visited rows as
  it walks so a resumed walk skips fetched URLs, and the clone
  slice keeps a mined-repos ledger in the frontier so a restart
  never re-mines finished repos. Wake-up protocol: acquire the
  instance lock with stale-pid detection, load and validate
  config, open databases, then recover by requeueing partial
  domains first (their recorded branches are the head of the
  queue). Exactly-where-it-stopped means frontier state at the
  last commit plus at most one repeated in-flight page, whose
  deposits are idempotent by node identity.
- Failure handling is a taxonomy, applied uniformly by the
  supervisor and slice entry points: transient fetch failures
  retry with backoff; dead browser processes respawn once per
  walk then degrade the slice; dead targets (unknown host, bad
  certificates, persistent 4xx) are recorded and skipped until
  a later cycle; invalid config reloads are rejected wholesale
  keeping the last-good config; disk-full stops slices,
  checkpoints, and exits with a structured event. Every failure
  lands in the event log with lane, ids, attempt, error class,
  and detail, which is also what stats and watch render, so no
  assessment ever needs raw SQL.
- Configuration gives the user full power, with auto-reload:
  TOML sections per slice (see the Downcroc map), validated on
  load with unknown keys rejected. A config watcher service
  hot-reloads live, including pool resizes: changing worker
  counts drains the browser pool gracefully and respawns it at
  the new size under the supervisor (ADR-0003). Only daemon
  host and port are restart-required, marked in the schema. A
  reload that fails validation keeps the last-good config
  running and logs the structured error.
- Loopback API on `127.0.0.1:6799` by default (our port; Downcroc
  uses 8765), per-run bearer token in
  `daemon.token` (0600) under the data dir. Only `/api/health` is
  public. Endpoints: stats, email kinds and sampled emails, walk
  tree for a domain, watch state snapshot (worker groups by
  behaviour, recent events, failures), and a stop control endpoint
  that triggers the same graceful drain. FastAPI plus uvicorn are
  the added dependencies, matching the Downcroc stack.
- The CLI is a thin client around the API, full stop. The daemon
  is the thing with everything: kernel handles, slice execution,
  frontier and graph state, the works. Everyone else talks to it
  through the API: the CLI (`stats`, `emails`, `tree`, `stop`,
  `update`), the watch TUI (polling the state snapshot endpoint,
  later an event stream), the web client (static bundle served by
  the daemon, session minted through the bearer-gated handoff),
  and the cron keepalive (health endpoint). No client opens the
  databases in daemon mode. Direct mode exists only during the
  migration (pre-daemon parity path in bootstrap) and is retired
  at the daemon milestone: no client subsystem remains that can
  run slices without the daemon (ADR-0001).
- Diagnostics unify on structured events: one JSONL event log per
  data dir (`event.name` plus fields: ids, counts, error class,
  detail, traceback on unexpected failures). `failures.jsonl`
  becomes a filtered view of the same stream rather than a second
  format.
- Deployment on the VM stays `setsid` for now, with the cron
  keepalive pinging `/api/health` and relaunching via the service
  lifecycle when the daemon is down.

Interactive CLI reuse from Downcroc:

- The design system comes over wholesale in spirit: custom Rich
  widgets from `cli/design/` (cards, keybars, heroes, code panels,
  callouts) instead of stock terminal chrome. WalkCroc screens
  (watch, tree, stats) are built from those primitives, so the
  look is the Downcroc look and the engine underneath stays
  swappable.
- `cli/client` pattern: one loopback HTTP client that attaches
  the per-run bearer token, shared by every command.
- `cli/updater/` pattern: check, download, verify, swap, restart,
  reusing the lifecycle shapes (lock, service.json) rather than the
  current bespoke update command internals.
- Parser structure: one module per command under `cli/commands/`,
  with snapshot tests for screens (pytest-textual-snapshot is
  already in the Downcroc dev stack).
- Config style follows Downcroc config sections: one TOML section
  per slice in the user config dir (XDG), code defaults in kernel
  config, user overrides win with no code change. Slice
  declarations (limits, patterns, endpoints) can live in TOML the
  way Downcroc provider declarations do, instead of hardcoded
  tables in code.

Migration to the daemon is itself incremental:

1. `serve` wraps the current mega loop unchanged; API is read-only
   (health, stats, emails, tree, watch state).
2. CLI switches its read commands to HTTP when reachable.
3. Stop moves behind the API; CLI `stop` becomes a client call
   plus the existing signal escalation as fallback.
4. The cron ping switches from process checks to the health
   endpoint and service relaunch.

## Information sourcing optimisation

Intel collection is the slowest part of the current crawl per
domain and the easiest to speed up structurally. Current costs,
measured in production:

- Collectors run sequentially inside each domain's HTTP walk, so
  a domain's intel phase (DNS, registries, HN, GitHub, graphwalk)
  adds tens of seconds after its pages, multiplied across worker
  threads competing for the same APIs
- GitHub intel in clone mode clones full repositories during the
  HTTP walk, and the clone lane then clones the same orgs again:
  the same expensive work, paid twice
- Nothing is cached across cycles: registry searches, HN queries,
  and DNS lookups repeat verbatim for partial and retried domains
- Unauthenticated API budgets (GitHub search especially) fail
  slowly through sleeps and retries instead of being budgeted

Target design, inside the slice model:

- **Intel is a durable work queue, not a phase.** HTTP and browser
  slices enqueue intel tasks (domain, kind) into a frontier
  `intel_queue` table as they discover domains and orgs. Intel
  slices drain that queue with their own worker pools, sized from
  the RAM and core budget in config. HTTP progress never waits on
  intel again.
- **One owner per external system.** clone_mine owns all git
  cloning. Intel slices use metadata APIs only (the GitHub intel
  path stops cloning; the duplicate clone cost disappears).
  DNS, registry, and HN clients live inside their owning slice
  behind the fetch port, rate-budgeted per source in config
  (requests per hour per source, token-bucket enforced by the
  supervisor port, shared across workers).
- **Kernel intel cache.** A frontier table keyed by
  (source, query) with payload and fetched-at timestamp, shared
  by slices, with per-source TTLs in config. Repeat cycles and
  sibling domains hit cache instead of the network. Cache hits
  are recorded as events so yield accounting stays honest.
- **Per-domain completion flags.** The frontier tracks which
  intel kinds are done per domain, so resumed partial domains and
  deepen passes run only missing collectors, never finished ones.
- **Batching where APIs allow.** DNS lookups run through one
  concurrent resolver with a capped pool; registry maintainer
  lookups are keyed by package name in cache, so ten domains
  sharing a package pay once.
- **Backpressure by budget.** Each source has a configured
  request budget; when exhausted, tasks stay queued (durable)
  instead of failing, and slices degrade to cache-only mode.
  Stats surfaces per-source budget use in watch and stats, so a
  starved source is visible instead of mysterious.

## 10. Effort sketch

| Step | Size |
|---|---|
| 1 acceptance harness | half day |
| 2 kernel extraction | half day, mostly imports |
| 3 skeleton + contract | half day |
| 4-6 pilot slices (dns, registries, hn, graphwalk) | one day total |
| 7 clone_mine | half day |
| 8 browser_walk | one day (pool behaviour is delicate) |
| 9 http_walk + orchestrator collapse | one day |
| 10 cleanup + single-file regeneration | half day |

About five focused days, each independently shippable and
revertible.
