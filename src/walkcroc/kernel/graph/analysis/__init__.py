"""Graph algorithms over a store snapshot (NetworkX).

Results are computed on demand from a snapshot; nothing here is
persisted, so analysis can never drift from the graph. Ranking covers
personalized and global PageRank, betweenness, k-core and eigenvector;
grouping covers Louvain, label propagation and clique percolation;
prediction proposes merge candidates; paths answer connectivity.

NetworkX ships incomplete type stubs, so every library call sits behind
the small seam in snapshot.py: typed signatures outside, casts at the
boundary inside. Algorithms never touch nx types.
"""

from __future__ import annotations

from walkcroc.kernel.graph.analysis.grouping import (
    cliques,
    communities,
    label_communities,
)
from walkcroc.kernel.graph.analysis.paths import shortest_path
from walkcroc.kernel.graph.analysis.prediction import merge_candidates
from walkcroc.kernel.graph.analysis.ranking import (
    bridges,
    cores,
    domain_signals,
    influence,
    personalized_pagerank,
)
from walkcroc.kernel.graph.analysis.snapshot import build_graph

__all__ = [
    "bridges",
    "build_graph",
    "cliques",
    "communities",
    "cores",
    "domain_signals",
    "influence",
    "label_communities",
    "merge_candidates",
    "personalized_pagerank",
    "shortest_path",
]
