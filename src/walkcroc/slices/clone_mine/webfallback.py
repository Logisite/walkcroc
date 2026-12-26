"""Web-page fallback for GitHub repo listing and zip download.

Used when the GitHub API refuses (rate limit): repo names come from the
org repositories page on github.com and source arrives through the same
archive zip a browser click on the repo page downloads. No API quota is
consumed on either path.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import zipfile
from pathlib import Path

import httpx

_UA = {"User-Agent": "Mozilla/5.0 (lead-research)"}
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_MAX_PAGES = 10
_MAX_FILE_BYTES = 2_000_000
_MAX_HITS = 5000


def list_org_repos_web(base_url: str, org: str) -> list[str]:
    """Repo names from the org repositories pages, in page order."""
    names: list[str] = []
    seen: set[str] = set()
    pattern = re.compile(rf'href="/{re.escape(org)}/([A-Za-z0-9_.-]+)"')
    excluded = {"repositories", "projects", "packages", "people", "teams"}
    with httpx.Client(timeout=25, follow_redirects=True) as client:
        for page in range(1, _MAX_PAGES + 1):
            resp = client.get(
                f"{base_url}/{org}",
                params={"tab": "repositories", "page": page},
                headers=_UA,
            )
            resp.raise_for_status()
            fresh = False
            for name in pattern.findall(resp.text):
                if name in excluded or name.startswith("."):
                    continue
                if name not in seen:
                    seen.add(name)
                    names.append(name)
                    fresh = True
            if not fresh:
                break
    return names


def download_repo_zip(base_url: str, org: str, repo: str, dest: Path) -> bool:
    """Download the repo archive zip (the browser UI download) into dest."""
    url = f"{base_url}/{org}/{repo}/archive/HEAD.zip"
    tmp_dir = Path(tempfile.mkdtemp(prefix="walkcroc-zip-"))
    try:
        archive = tmp_dir / "repo.zip"
        with (
            httpx.Client(timeout=300, follow_redirects=True) as client,
            client.stream("GET", url, headers=_UA) as resp,
            archive.open("wb") as out,
        ):
            resp.raise_for_status()
            for chunk in resp.iter_bytes(1 << 20):
                out.write(chunk)
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(dest)
        entries = list(dest.iterdir())
        if len(entries) == 1 and entries[0].is_dir():
            root = entries[0]
            for child in list(root.iterdir()):
                child.rename(dest / child.name)
            root.rmdir()
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        return False
    else:
        return True
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def sweep_files(path: Path) -> list[tuple[str, str]]:
    """Email hits over plain files, for zip trees without a .git dir."""
    hits: list[tuple[str, str]] = []
    for fpath in sorted(path.rglob("*")):
        if not fpath.is_file() or fpath.stat().st_size > _MAX_FILE_BYTES:
            continue
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for email in _EMAIL_RE.findall(text):
            hits.append((str(fpath.relative_to(path)), email.lower()))
            if len(hits) >= _MAX_HITS:
                return hits
    return hits
