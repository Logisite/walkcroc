"""Mechanical checks referenced by the AGENTS.md contract inventory."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_TEXT = (".py", ".md", ".toml", ".txt")


def _files(*roots: str, suffixes: tuple[str, ...] = (".py",)) -> Iterator[Path]:
    for name in roots:
        base = ROOT / name
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if (
                path.is_file()
                and path.suffix in suffixes
                and "__pycache__" not in path.parts
            ):
                yield path


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def _lines(path: Path) -> Iterator[tuple[int, str]]:
    text = path.read_text(encoding="utf-8", errors="ignore")
    yield from enumerate(text.splitlines(), 1)


def no_noqa() -> list[str]:
    pattern = re.compile(r"#\s*noqa")
    return [
        f"{_rel(path)}:{number}: noqa suppression"
        for path in _files("src", "tests", "scripts")
        for number, line in _lines(path)
        if pattern.search(line)
    ]


def type_ignore_justified() -> list[str]:
    out: list[str] = []
    for path in _files("src", "tests", "scripts"):
        for number, line in _lines(path):
            marker = "type: " + "ignore"
            start = line.find(marker)
            if start < 0:
                continue
            rest = line[start + len(marker) :].strip()
            if rest.startswith("["):
                close = rest.find("]")
                rest = rest[close + 1 :].strip() if close >= 0 else rest
            if rest.startswith("#") and len(rest) > 2:
                continue
            out.append(f"{_rel(path)}:{number}: unjustified type " + "ignore")
    return out


def no_todo() -> list[str]:
    pattern = re.compile(r"\b(" + "TO" + "DO|FIX" + "ME)\b")
    out: list[str] = []
    for path in _files("src", "tests", "scripts"):
        for number, line in _lines(path):
            found = pattern.search(line)
            if found:
                out.append(f"{_rel(path)}:{number}: {found.group(0)}")
    return out


def no_em_dash() -> list[str]:
    return [
        f"{_rel(path)}:{number}: em-dash"
        for path in _files("src", "tests", "scripts", "docs", suffixes=_TEXT)
        for number, line in _lines(path)
        if "\u2014" in line
    ]


def print_in_daemon() -> list[str]:
    pattern = re.compile(r"(?<![\w.])print\(")
    return [
        f"{_rel(path)}:{number}: print in daemon path"
        for path in _files("src/walkcroc/daemon")
        for number, line in _lines(path)
        if pattern.search(line)
    ]


def architecture() -> list[str]:
    """One-way layer edges, mirroring tests/test_architecture.py."""
    import ast

    src = ROOT / "src" / "walkcroc"
    forbidden = {
        "kernel": {"slices", "daemon", "cli", "bootstrap", "migrations"},
        "slices": {"daemon", "cli", "bootstrap", "migrations"},
        "daemon": {"cli", "migrations"},
        "cli": {"slices", "bootstrap", "migrations"},
    }
    out: list[str] = []
    for path in sorted(src.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(src)
        layer = rel.parts[0] if len(rel.parts) > 1 else "root"
        blocked = forbidden.get(layer, set())
        if not blocked:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            for name in names:
                parts = name.split(".")
                if parts[0] == "walkcroc" and len(parts) > 1 and parts[1] in blocked:
                    out.append(
                        f"{_rel(path)}:{node.lineno}: {layer} may not import {name}"
                    )
    return out


def module_size() -> list[str]:
    import module_size as gate

    return [] if gate.main() == 0 else ["a module exceeds the line limit"]


CHECKS: dict[str, Callable[[], list[str]]] = {
    "architecture": architecture,
    "module_size": module_size,
    "no_em_dash": no_em_dash,
    "no_noqa": no_noqa,
    "no_todo": no_todo,
    "print_daemon": print_in_daemon,
    "type_ignore": type_ignore_justified,
}
