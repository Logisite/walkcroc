#!/usr/bin/env python3
"""Project gate: lint, types, tests, metrics in one versioned chain.

Usage: uv run python scripts/gate.py [--lint|--types|--test|--metrics]

Each stage tees full output to $GATE_LOG_DIR/<stage>.log (default
logs/gate under the project root) and prints only the tail.
Thresholds and flags live here and in pyproject.toml, nowhere else.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGDIR = Path(os.environ.get("GATE_LOG_DIR", ROOT / "logs" / "gate"))


def _pytest_stage() -> list[str]:
    """Pytest with no internet: a network namespace with loopback when possible."""
    if os.geteuid() == 0 and shutil.which("unshare") and shutil.which("ip"):
        inner = "ip link set lo up && exec uv run --offline pytest -q"
        return ["unshare", "-n", "--", "bash", "-c", inner]
    return ["uv", "run", "pytest", "-q"]


STAGES: dict[str, list[list[str]]] = {
    "lint": [
        ["uv", "run", "ruff", "check", "--fix", "."],
        ["uv", "run", "ruff", "format", "."],
        ["uv", "run", "ruff", "check", "."],
        ["uv", "run", "ruff", "format", "--check", "."],
        ["uv", "lock", "--check"],
        [
            "uv",
            "run",
            "python",
            "-m",
            "compileall",
            "-q",
            "src",
            "tests",
            "scripts",
        ],
    ],
    "types": [["uv", "run", "basedpyright", "src/walkcroc"]],
    "test": [_pytest_stage()],
    # Block complexity stays strict (B); small slice modules legitimately
    # rank B on maintainability, so module/average thresholds are B.
    "metrics": [
        ["uv", "run", "python", "scripts/module_size.py"],
        ["uv", "run", "python", "scripts/contract.py"],
        ["uv", "run", "radon", "cc", "src/walkcroc", "-s"],
        [
            "uv",
            "run",
            "xenon",
            "--max-absolute",
            "B",
            "--max-modules",
            "B",
            "--max-average",
            "B",
            "src/walkcroc",
        ],
        [
            "uv",
            "run",
            "vulture",
            "src/walkcroc",
            "whitelist.py",
            "--min-confidence",
            "80",
            "--exclude",
            "*browser_walk/render.py",
        ],
    ],
}


def run_stage(name: str, cmds: list[list[str]]) -> bool:
    LOGDIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGDIR / f"{name}.log"
    ok = True
    with log_path.open("w") as log:
        for cmd in cmds:
            proc = subprocess.run(
                cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=False
            )
            if proc.returncode != 0:
                ok = False
    tail = log_path.read_text(errors="ignore").splitlines()[-3:]
    print(f"== {name} {'ok' if ok else 'FAILED'} (full log: {log_path})")
    for line in tail:
        print(f"   {line}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lint", action="store_true")
    parser.add_argument("--types", action="store_true")
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--metrics", action="store_true")
    args = parser.parse_args()
    wanted = [
        name
        for name, flag in (
            ("lint", args.lint),
            ("types", args.types),
            ("test", args.test),
            ("metrics", args.metrics),
        )
        if flag
    ] or list(STAGES)
    results = [run_stage(name, STAGES[name]) for name in wanted]
    ok = all(results)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
