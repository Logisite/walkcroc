"""Commit author mining over a local git checkout."""

from __future__ import annotations

import subprocess
from collections import Counter
from pathlib import Path


def git_log_authors(
    path: Path, git: str, timeout: int = 180
) -> Counter[tuple[str, str]]:
    out = subprocess.run(
        [git, "-C", str(path), "log", "--all", "--format=%an%x1f%ae"],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    counts: Counter[tuple[str, str]] = Counter()
    for line in (out.stdout or "").splitlines():
        if "\x1f" not in line:
            continue
        name, email = line.split("\x1f", 1)
        counts[(name.strip(), email.strip().lower())] += 1
    return counts
