"""Package-registry intelligence: npm + PyPI maintainer emails.

Maintainer identities are public registry metadata by design, and they
leak exactly the addresses lead-gen needs (found in practice:
Skyvern's npm maintainers, Spur's Brindha via @spurtest/cli, Jay's
company address via PyPI daft). Both registries are queried over their
public JSON APIs; results deposit into the graph as
person -maintainer_of-> package(npm:/pypi:) and person -has_email-> email.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _get(url: str, timeout: int = 25):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _deposit_maintainer(graph, name: str, email: str, pkg_label: str, source: str) -> None:
    email = email.strip().lower()
    if not _EMAIL_RE.fullmatch(email):
        return
    person = name.strip() if name and name.strip() else email.split("@")[0]
    graph.add_edge("person", person, "has_email", "email", email, source)
    graph.add_edge("person", person, "maintainer_of", "repo", pkg_label, source)


def npm_search(graph, query: str, size: int = 10, seed_domains=None) -> dict:
    """Search npm by text; deposit maintainers of the top packages."""
    stats = {"query": query, "packages": 0, "maintainers": 0, "errors": []}
    try:
        data = _get("https://registry.npmjs.org/-/v1/search?"
                    + urllib.parse.urlencode({"text": query, "size": size}))
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(type(e).__name__)
        return stats
    for obj in data.get("objects", [])[:size]:
        pkg = obj.get("package", {})
        name = pkg.get("name")
        if not name:
            continue
        label = f"npm:{name}"
        graph.upsert_node("repo", label, {"registry": "npm", "name": name,
                                          "homepage": pkg.get("links", {}).get("npm", "")})
        stats["packages"] += 1
        for m in pkg.get("maintainers", []) or []:
            email = m.get("email") or ""
            if email:
                if seed_domains:
                    dom = email.partition("@")[2].lower()
                    if not any(dom == s or dom.endswith("." + s) for s in seed_domains):
                        stats["noise_skipped"] = stats.get("noise_skipped", 0) + 1
                        continue
                _deposit_maintainer(graph, m.get("name") or "", email, label,
                                    f"https://www.npmjs.com/package/{name}")
                stats["maintainers"] += 1
    return stats


def pypi_project(graph, project: str, seed_domains=None) -> dict:
    """Deposit maintainers from PyPI JSON metadata for one project."""
    stats = {"project": project, "maintainers": 0, "errors": []}
    try:
        data = _get(f"https://pypi.org/pypi/{urllib.parse.quote(project)}/json")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(type(e).__name__)
        return stats
    info = data.get("info", {}) or {}
    label = f"pypi:{project}"
    graph.upsert_node("repo", label, {"registry": "pypi", "name": project,
                                      "homepage": info.get("home_page") or info.get("project_url") or ""})
    seen: set[str] = set()
    for field in ("maintainer_email", "author_email"):
        raw = info.get(field) or ""
        for name, email in re.findall(r"([^<>]+)<([^>]+)>", raw) or [(None, raw)]:
            for e in _EMAIL_RE.findall(email or ""):
                if e.lower() in seen:
                    continue
                if seed_domains:
                    dom = e.partition("@")[2].lower()
                    if not any(dom == s or dom.endswith("." + s) for s in seed_domains):
                        stats["noise_skipped"] = stats.get("noise_skipped", 0) + 1
                        continue
                seen.add(e.lower())
                _deposit_maintainer(graph, (name or "").strip(), e, label,
                                    f"https://pypi.org/project/{project}/")
                stats["maintainers"] += 1
    return stats


def collect_for_domain(graph, domain: str, package_hints: list[str] | None = None) -> dict:
    """npm search by domain/company token + PyPI for hinted project names."""
    stats = {"domain": domain, "npm": [], "pypi": []}
    token = domain.split(".")[0]
    stats["npm"].append(npm_search(graph, token, seed_domains={domain} if domain else None))
    for proj in (package_hints or []):
        # hint may be "npm:<name>" or "pypi:<name>" or a bare project name
        if proj.startswith("pypi:"):
            stats["pypi"].append(pypi_project(graph, proj[5:]))
        elif proj.startswith("npm:"):
            stats["npm"].append(npm_search(graph, proj[4:]))
        else:
            stats["pypi"].append(pypi_project(graph, proj))
    return stats
