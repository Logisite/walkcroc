"""Composition root: builds ctx from config, runs enabled slices."""

from __future__ import annotations

from walkcroc.bootstrap.context import build_context
from walkcroc.bootstrap.cycle import run_cycle
from walkcroc.bootstrap.progress import checkpoint

__all__ = ["build_context", "checkpoint", "run_cycle"]
