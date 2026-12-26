"""Graph store: people / companies / domains / repos / accounts / emails.

SQLite-backed node+edge graph (WAL, thread-safe via a lock). Nodes are
keyed by (kind, normalised label) so the same person discovered via
GitHub, npm, and a homepage collapses into one node; edges carry the
provenance (source URL/API, timestamp) of every relationship claim.

Node types:  person | company | domain | repo | account | email | page
Edge types:  authored_commit | contributor_to | maintainer_of |
             member_of | works_at | owns_domain | publishes_package |
             found_on | reports_to | same_as_candidate | mentions

The graph is the integration point for every intel module: HTTP crawl,
GitHub, registries, DNS, HN, and archives all deposit here, and
relationship walking (graphwalk) traverses edges to discover new
people/companies/repos that no single source listed directly.

The class composes behaviour mixins: deposits (writes), queries
(reads and neighbourhoods) and stats (aggregates). This module owns the
store lifecycle: connection, transactions, checkpoints and the DuckDB
read handle.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from walkcroc.kernel.graph.models import GraphBase
from walkcroc.kernel.graph.provenance import Provenance
from walkcroc.kernel.graph.store.base import StoreBase
from walkcroc.kernel.graph.store.deposits import Deposits
from walkcroc.kernel.graph.store.queries import Queries
from walkcroc.kernel.graph.store.stats import Stats

if TYPE_CHECKING:
    from walkcroc.kernel.graph.duckread import DuckReader

__all__ = ["GraphDB"]


class GraphDB(Deposits, Queries, Stats, Provenance, StoreBase):
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_path = Path(db_path)
        self._duck_reader = None
        self._lock = threading.RLock()
        self._engine: Engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"timeout": 30, "check_same_thread": False},
        )
        with self._engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA synchronous=NORMAL"))
            conn.commit()
        GraphBase.metadata.create_all(self._engine)

    def checkpoint(self) -> None:
        for attempt in range(3):
            try:
                with self._lock, self._engine.begin() as conn:
                    conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
            except Exception:
                time.sleep(0.1 * (attempt + 1))
            else:
                return

    @contextmanager
    def transaction(self) -> Generator[Session, None, None]:
        with self._lock, Session(self._engine) as session:
            try:
                yield session
            except Exception:
                session.rollback()
                raise
            else:
                session.commit()

    def _duck(self) -> DuckReader:
        if self._duck_reader is None:
            from walkcroc.kernel.graph.duckread import DuckReader

            self._duck_reader = DuckReader(self._db_path)
        return self._duck_reader

    def close(self) -> None:
        with self._lock:
            if self._duck_reader is not None:
                self._duck_reader.close()
                self._duck_reader = None
            self._engine.dispose()
