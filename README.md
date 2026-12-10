# leadcrawler

Exhaustive, resumable email-yielding web crawler + intel graph for
internship lead generation. Robots-aware, multi-source, **no hardcoded
seed lists** — domains come from project files, YC batch JSON, Hacker
News threads, certificate-transparency logs, Common Crawl, package
registries, DNS, GitHub, and outbound-link expansion.

Built for `/root/projects/internship/`. Findings flow into that project's
Markdown lead files; this package is the engine.

## Layout (layered, bottom-up)

```text
src/leadcrawler/
  core/     config.py (tunables/wordlists) · models.py (pydantic boundary models)
  fetch/    robots.py (protego) · fetcher.py (httpx) · sitemap.py
  parse/    extract.py (BeautifulSoup, mailto/cfemail/de-obfuscation, classification)
  store/    frontier.py (SQLite resume) · graphdb.py (people/companies/repos/emails graph)
  intel/    github.py · registries.py · dns.py · hn.py · archive.py · graphwalk.py · seeds.py
  engine/   engine.py (domain-parallel BFS, supervisor fallbacks, browser queue)
  cli/      cli.py (argparse, continuous mode, STOP file, signals)
alembic/    schema migrations for the SQLite stores (baseline 0001)
tests/      smoke (fixture HTTP server) · graph deposits · clone-mode mining
browser_worker_vm.py   Camoufox sidecar that runs on the Cloud Shell VM
discover_domains.py    appends NEW domains w/ provenance to leads/discovered-domains.tsv
make_registry.py       regenerates leads/all-domains.txt from live state
leadcrawler.py         generated single-file build (package is the source of truth)
```

## Install

```bash
uv sync                      # project env (pyproject.toml)
# or system-wide:
uv pip install --system httpx beautifulsoup4 lxml protego tqdm alembic sqlalchemy pydantic
```

## Run

Operator console (all commands; `leadcrawler explain` prints usage):

```bash
leadcrawler crawl --from-project --workers 16 --max-pages 10 --max-domains 40
leadcrawler crawl --from-project --continuous --cycle-sleep 180 \
    --intel-dns --intel-registries --intel-hn --intel-github --github-mode clone \
    --graph-expand-depth 1
leadcrawler discover --sources yc,hn,hn-show,outbound   # appends NEW domains w/ provenance
leadcrawler registry                                    # regenerates all-domains.txt
leadcrawler stats                                       # frontier/graph/results status JSON
leadcrawler stop                                        # graceful halt (touch STOP)
```

The engine CLI also works directly (`python3 -m leadcrawler.cli.cli ...`);
`leadcrawler crawl --help` shows every engine flag. `crawl` is the only
command that takes engine flags — see its help after the subcommand.

Key flags: `--workers --max-pages --max-depth --delay --budget --max-domains
--out-dir --with-crtsh --with-commoncrawl --intel-{github,registries,dns,hn,
archive} --github-mode {api,clone,both} --graph-expand-depth --no-robots
--proxy` (opt-in; default direct egress).

## Outputs (append-only, resumable)

`results.jsonl` (one line per page, fsynced per page) · `frontier.db`
(SQLite WAL resume) · `graph.db` (relationship graph) · `browser_queue.jsonl`
(JS-empty pages for the Camoufox sidecar) · `state.json` (crash checkpoint)
· `crawler.log`. Restarting the same command skips finished domains.

## Schema migrations (Alembic)

```bash
alembic upgrade head        # baseline: graph nodes/edges + frontier domains/visited
LEADCRAWLER_DB=/path/to.db alembic upgrade head   # non-default location
```

## Tests

```bash
python3 -m pytest tests/ -q     # 3 suites: smoke (fixture HTTP server), graph deposits, clone mining
# or without pytest:
PYTHONPATH=src python3 tests/test_smoke.py
PYTHONPATH=src python3 tests/test_graph.py
PYTHONPATH=src python3 tests/test_github_clone.py
```

## Operator console (`leadcrawler` entry point)

| Command | What it does |
|---|---|
| `leadcrawler crawl [engine flags]` | Run the crawler (`crawl --help` shows engine flags) |
| `leadcrawler discover --sources yc,hn,hn-show,outbound,crtsh,gh-trending` | Append NEW domains w/ provenance to `leads/discovered-domains.tsv` |
| `leadcrawler registry` | Regenerate `leads/all-domains.txt` from live state |
| `leadcrawler stats [--out-dir DIR]` | Frontier/graph/results/discovery status as JSON |
| `leadcrawler explain` | Print usage docs |
| `leadcrawler stop [--out-dir DIR]` | Graceful halt (touch STOP in out-dir) |

State saving: every page flush+fsyncs `results.jsonl`, checkpoints the
SQLite frontier (WAL truncate) and writes `state.json`; the VM deep
crawler mirrors this with per-page fsync + a `.state.json` sidecar and
resumes from its JSONL on restart. Kill either walker mid-page and
restarting the same command continues where it stopped.

Schema: `alembic upgrade head` creates graph/frontier tables (baseline
0001; `LEADCRAWLER_DB` overrides the DB path).

## Rules baked in

Only printed/published addresses count as found · conflicts stay flagged ·
demo/testimonial/third-party addresses are excluded by classification ·
generic inboxes are labelled, never mixed with personal leads. See
`notes/email-routes.md` and `notes/how-to-update.md` in the project root.
