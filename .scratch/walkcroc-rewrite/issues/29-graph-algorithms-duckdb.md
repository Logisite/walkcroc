# 29: Graph algorithms + DuckDB read layer (2+3, no storage change)

**What to build:** Two library layers over the existing store,
installed and pinned through **uv** like every other dependency
in this project. We are pro-dependency: where a maintained
library does a job better than hand-rolled code, we use the
library, declare it in `pyproject.toml`, and lock it with uv.
Storage does not change.

**Layer 3 — DuckDB read layer.** The daemon's read paths (node
neighbourhood both directions, multi-hop walks, provenance-
grouped email export, per-domain rollups, kind distribution
incl. unclassified count, degree scoring inputs) run through
DuckDB over the same SQLite tables. Writes stay on the
SQLAlchemy/SQLite path exactly as today. Multi-hop neighbourhoods
("within N hops of this domain/company") are single recursive
queries instead of hand-stitched joins. DuckDB is a declared,
locked dependency; there is no fallback path to maintain.

**Layer 2 — Graph algorithms (NetworkX).** NetworkX is loaded
with the graph from the store (via the DuckDB/SQLite read path)
and provides: community/cluster detection (group addresses and
accounts into organisations), centrality scoring (rank companies
by connected people — feeds scheduler prioritisation), shortest
paths between any two nodes ("how is this person connected to
that company"), and connected-component analysis for
duplicate-person merging candidates across HN/GitHub/npm.
Algorithms run on snapshots in-process; results are computed on
demand (reorg pass or CLI/API query), never shadow-stored.

Explicitly out: replacing the SQLite store with a graph
database (FalkorDBLite etc.) and format migration. igraph
remains a benchmark candidate only if NetworkX timings at
production size prove insufficient; if adopted it joins through
the same uv declaration, wheels only.

## Deployment

All dependencies through uv only: `uv add duckdb networkx`,
locked in `uv.lock`, verified by `uv sync --frozen` in a fresh
venv. No pip, no apt, no system packages, no bundled servers.

## Scope of implementation (after evaluation gate)

1. DuckDB read layer behind the existing GraphDB read methods
   (neighbors, export_emails, emails_for_domain, stats).
2. NetworkX graph builder (nodes/edges from a read snapshot,
   kind/props preserved as node attributes).
3. Algorithm queries: communities, centrality ranking,
   shortest path, component/merge candidates; exposed as
   reorg outputs and CLI/API queries in a follow-up ticket.
4. Benchmark report first (docs/evaluations), decision gate,
   then implementation tickets split per layer.

**Blocked by:** 27, 28 (neighbourhood surface and classification
baseline exist to measure against)

**Status:** done

- [x] Benchmark: DuckDB vs SQLite on production-sized copy for
      neighbourhood (1-3 hops), provenance export, kind
      distribution, degree rollups — latency recorded
- [x] Benchmark: NetworkX load time and algorithm timings
      (communities, centrality, shortest path) at production size
- [x] Fresh-venv `uv sync --frozen` passes with duckdb +
      networkx declared in pyproject/uv.lock (no pip, no system
      packages, no native build steps)
- [x] Decision recorded in docs/evaluations; follow-up
      implementation tickets specified per layer (read layer
      first, algorithms second)
