"""Web-page fallback for GitHub repo listing.

Used when the GitHub API refuses (rate limit): repo names come from the
org repositories page on github.com, consuming no API quota. Source
itself still arrives over the git protocol (see clone_mine).
"""

from __future__ import annotations

import re

import httpx

_UA = {"User-Agent": "Mozilla/5.0 (lead-research)"}
_MAX_PAGES = 10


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
