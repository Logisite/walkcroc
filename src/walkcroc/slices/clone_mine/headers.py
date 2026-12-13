"""Header and comment email sweep over a local git checkout."""

from __future__ import annotations

import subprocess
from pathlib import Path

_EMAIL_RE = "[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\\.[A-Za-z]{2,}"


def git_header_grep(path: Path, git: str, timeout: int = 180) -> list[tuple[str, str]]:
    out = subprocess.run(
        [git, "-C", str(path), "grep", "-I", "-E", "-o", _EMAIL_RE, "HEAD"],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    hits: list[tuple[str, str]] = []
    for line in (out.stdout or "").splitlines()[:5000]:
        if ":" not in line:
            continue
        fpath, _, email = line.rpartition(":")
        hits.append((fpath, email.strip().lower()))
    return hits
