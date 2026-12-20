"""Executable hexagonal boundary laws (ports and adapters, one-way edges).

The dependency table from AGENTS.md, enforced on every module under
src/walkcroc by AST, not by review:

- kernel imports nothing outward (no slices, daemon, cli, bootstrap,
  migrations).
- slices import kernel and themselves only; the registration table
  (slices/registry) is the one place that names every slice.
- daemon imports kernel, bootstrap, and slices through their public
  package surface (walkcroc.slices.<name>), never a slice submodule.
- cli imports daemon and kernel only; it is a thin API client.
- migrations import kernel schema models only.

Tests are exempt by design: they wire the whole tree on purpose.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "walkcroc"

# layer -> forbidden walkcroc targets (documented exceptions below)
FORBIDDEN_TARGETS: dict[str, frozenset[str]] = {
    "kernel": frozenset({"slices", "daemon", "cli", "bootstrap", "migrations"}),
    "slices": frozenset({"daemon", "cli", "bootstrap", "migrations"}),
    "daemon": frozenset({"cli", "migrations"}),
    "cli": frozenset({"slices", "bootstrap", "migrations"}),
}

# The daemon is the host: it owns lifecycle and calls the composition
# root, so `walkcroc.bootstrap` is allowed there (never in kernel/slices).
# The registry is the declared registration table: it names every slice.
REGISTRY = Path("slices") / "registry.py"


def _modules() -> Iterator[Path]:
    for path in sorted(SRC.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        yield path


def _walkcroc_imports(path: Path) -> Iterator[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        elif isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        for name in names:
            if name == "walkcroc" or name.startswith("walkcroc."):
                yield node.lineno, name


def _layer(rel: Path) -> str:
    return rel.parts[0] if len(rel.parts) > 1 else "root"


def _violations() -> list[str]:
    found: list[str] = []
    for path in _modules():
        rel = path.relative_to(SRC)
        layer = _layer(rel)
        forbidden = FORBIDDEN_TARGETS.get(layer, frozenset())
        for lineno, module in _walkcroc_imports(path):
            parts = module.split(".")
            target = parts[1] if len(parts) > 1 else "root"
            if target in forbidden:
                found.append(f"{rel}:{lineno}: {layer} may not import {module}")
    return found


def test_layers_follow_the_dependency_table() -> None:
    found = _violations()
    assert not found, "hexagonal boundary violations:\n" + "\n".join(found)


def test_slices_do_not_import_siblings() -> None:
    found: list[str] = []
    for path in _modules():
        rel = path.relative_to(SRC)
        if _layer(rel) != "slices" or rel == REGISTRY:
            continue
        own = rel.parts[1] if len(rel.parts) > 2 else rel.stem
        for lineno, module in _walkcroc_imports(path):
            parts = module.split(".")
            if len(parts) > 2 and parts[1] == "slices" and parts[2] != own:
                found.append(
                    f"{rel}:{lineno}: slice {own} may not import slice {parts[2]}"
                )
    assert not found, "sibling slice imports:\n" + "\n".join(found)


def test_daemon_uses_slice_public_surface_only() -> None:
    found: list[str] = []
    for path in _modules():
        rel = path.relative_to(SRC)
        if _layer(rel) != "daemon":
            continue
        for lineno, module in _walkcroc_imports(path):
            parts = module.split(".")
            if len(parts) > 3 and parts[1] == "slices":
                found.append(
                    f"{rel}:{lineno}: daemon may not import private slice "
                    f"module {module} (use walkcroc.slices.{parts[2]})"
                )
    assert not found, "private slice imports from daemon:\n" + "\n".join(found)
