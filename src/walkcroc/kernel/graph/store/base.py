"""Shared dependencies for the graph store behaviour mixins."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.engine import Engine

    from walkcroc.kernel.graph.duckread import DuckReader


def norm_label(kind: str, label: str) -> str:
    lab = label.strip()
    if kind in ("email", "domain"):
        lab = lab.lower()
    if kind == "domain":
        lab = lab.removeprefix("www.").rstrip("/")
    if kind == "account":
        lab = lab.lstrip("@").lower()
    return lab


class StoreBase:
    """State every graph behaviour mixin reads from the one store."""

    _lock: threading.RLock
    _engine: Engine
    _db_path: Path
    _duck_reader: DuckReader | None

    def _duck(self) -> DuckReader:
        raise NotImplementedError
