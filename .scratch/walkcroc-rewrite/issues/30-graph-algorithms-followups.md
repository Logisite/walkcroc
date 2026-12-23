# 30: Remaining graph algorithms + scheduler integration

**What to build:** The rest of the ranked top-10 algorithm list from ticket 29, plus feeding analysis output into scheduling: connected components (duplicate-person merge candidates across HN/GitHub/npm), label propagation (infer email kind / org membership for unclassified remainder), link prediction scored candidates (Adamic-Adar), betweenness centrality (bridge people), k-core decomposition (core team vs peripheral mentions), eigenvector/Katz centrality, clique percolation (overlapping teams). Scheduler prioritisation consumes personalized PageRank and community size from ticket 29's analysis layer instead of raw degree counts alone; outputs render in watch/stats and the reorg report.

**Blocked by:** 29

**Status:** ready-for-agent

- [ ] Components + link-prediction merge candidates emitted by reorg with scores
- [ ] Label propagation classifies remaining unlabelled email/person nodes (measured against deposit kinds)
- [ ] Scheduler ranking uses PageRank/community signals; before/after domain order recorded on a fixture graph
- [ ] Betweenness, k-core, eigenvector, clique percolation exposed as CLI/API analysis queries
