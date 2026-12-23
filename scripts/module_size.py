"""Module shape gate: every module stays under the project line limit.

The 400-line rule is a contract in AGENTS.md, so it is checked here
rather than left to review. Counts physical lines of every Python
module under src/ and tests/ and fails with the offenders listed.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 400
SCANNED = ("src", "tests", "scripts")


def _modules() -> list[Path]:
    found: list[Path] = []
    for name in SCANNED:
        base = ROOT / name
        if base.exists():
            found.extend(
                path for path in base.rglob("*.py") if "__pycache__" not in path.parts
            )
    return sorted(found)


def main() -> int:
    over: list[tuple[int, str]] = []
    for path in _modules():
        lines = len(path.read_text(encoding="utf-8", errors="ignore").splitlines())
        if lines > LIMIT:
            over.append((lines, str(path.relative_to(ROOT))))
    if not over:
        sys.stdout.write(
            f"module-size ok: {len(_modules())} modules under {LIMIT} lines\n"
        )
        return 0
    for lines, name in sorted(over, reverse=True):
        sys.stdout.write(f"{name}: {lines} lines (limit {LIMIT})\n")
    return 1


if __name__ == "__main__":
    sys.exit(main())
