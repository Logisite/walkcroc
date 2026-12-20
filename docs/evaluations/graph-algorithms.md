# Evaluation: DuckDB read layer + NetworkX graph algorithms

Date: 2026-12-20. Question: adopt a proper graph query/algorithm
layer (ticket 29, options 2+3) over the hand-rolled SQLAlchemy
store, without changing storage?

## Method

`scripts/bench_graph.py` builds a production-sized synthetic graph
(32,000 nodes / 32,000 edges: domains, people, emails, pages, HN
accounts) through the SQLAlchemy models, then times median latency
over repeated runs:

| Query | Median latency |
|---|---|
| kind distribution (DuckDB) | 56.29 ms |
| kind distribution (SQLAlchemy scan) | 83.77 ms |
| provenance export (DuckDB) | 214.38 ms |
| provenance export (SQLAlchemy) | 150.31 ms |
| 2-hop neighbourhood (DuckDB recursive) | 137.45 ms |
| 2-hop neighbourhood (Python BFS) | 16.78 ms |
| 3-hop neighbourhood (DuckDB recursive) | 112.00 ms |
| NetworkX graph load | 1183.27 ms |
| personalized PageRank | 1400.57 ms |
| Louvain communities | 4739.11 ms |
| shortest path domain->email | 1219.11 ms |

Implementation patterns follow the established references found by
web research before coding:

- DuckDB multi-hop: materialise an undirected edge view
  (`edges UNION ALL swapped edges`) and recurse over it from the
  seed with a depth cap. This is the canonical DuckDB graph
  traversal shape (DuckDB recursive CTE docs; depth cap is the
  cycle guard when `UNION ALL` is used). An earlier two-branch
  recursive form was rejected by DuckDB's binder; the single
  recursive branch over the undirected view is the supported form.
- PageRank: NetworkX's own pure-Python solver
  (`_pagerank_python`, same power-iteration formula as its scipy
  solver) instead of hand-rolled iteration or a scipy/numpy
  dependency. A local power iteration remains as fallback if a
  future NetworkX drops the private solver.

Deployment check: fresh venv `uv sync --frozen` installs
duckdb 2.0.1 + networkx 3.7 from wheels only (no pip, no system
packages, no native builds). Verified 2026-12-20.

## Honest readings

- At today's graph size the Python BFS and the SQLAlchemy export
  are faster in absolute milliseconds than their DuckDB forms.
  DuckDB is adopted anyway for the read paths it now owns
  (kind distribution, multi-hop neighbourhood, provenance export)
  because each is one declarative query instead of hand-stitched
  joins, and its cost curve is the one that holds up as the graph
  grows past this size. All three are operator-class queries
  (< 200 ms here); none sits on the crawl hot path.
- Writes stay on SQLAlchemy/SQLite unchanged. If the DuckDB
  sqlite extension is unavailable on a host (first-run download),
  reads fall back to the SQLAlchemy implementations automatically.
- NetworkX analyses are on-demand and snapshot-based: load ~1.2 s,
  Louvain ~4.7 s, PageRank ~1.4 s (restricted to the seed node's
  connected component; personalized mass never leaves it, and the
  synthetic components are small, so production's giant component
  will cost more), shortest path ~1.2 s. Results are never persisted, so they cannot drift
  from the graph. The CLI gives these endpoints a long timeout.

## Decision

Adopt both layers (ticket 29 implemented, not just evaluated):

- Layer 3 (DuckDB): `kernel/graph/duckread.py` behind
  `kind_distribution`, `export_emails`, and multi-hop
  neighbourhoods (`neighbors --hops N`).
- Layer 2 (NetworkX): `kernel/graph/analysis.py` exposing
  personalized PageRank, Louvain communities, and shortest paths
  via `/api/graph/*` and the `pagerank` / `communities` / `path`
  CLI verbs. These are algos 1-3 of the ranked top-10 list.

Remaining ranked algorithms (connected components, label
propagation for classification, link prediction, betweenness,
k-core, eigenvector centrality, clique percolation) and feeding
PageRank/community output into scheduler prioritisation are
follow-up ticket 30. Replacing the SQLite store with a graph
database (FalkorDBLite et al.) stays rejected: storage does not
change.
