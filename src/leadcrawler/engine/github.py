"""GitHub intelligence: orgs → repos → contributors → commit-author emails.

This is the codified version of the manual GitHub passes (API queries +
full-history clone mining). Unauthenticated GitHub API allows ~60 req/hr
per IP, so calls are bounded and every failure is recorded, not fatal:

- org members endpoint is often empty for public orgs → contributors and
  commit authors are the reliable people source.
- Commit author emails: recent commits on active repos are heavily
  noreply-masked; older commits frequently carry real addresses. We scan
  the first pages of recent history (configurable) and keep every
  non-noreply author email found, with the commit count as evidence.

Graph deposits: account(github:org) -has_repo-> repo node;
person -contributor_to/authored_commit-> repo; person -has_account->
account(github:login); person -has_email-> email; person -works_at->
company (from profile company field); account -blog-> domain.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.request

log = logging.getLogger(__name__)


def _api(path: str, timeout: int = 20):
    req = urllib.request.Request(
        f"https://api.github.com{path}",
        headers={"User-Agent": "lead-research-crawler", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _person_from_user(graph, user: dict, source: str) -> str | None:
    login = user.get("login")
    if not login:
        return None
    name = user.get("name") or login
    pid = graph.upsert_node("person", name, {"github_login": login})
    graph.add_edge("person", name, "has_account", "account", f"github:{login}", source)
    email = user.get("email")
    if email:
        graph.add_edge("person", name, "has_email", "email", email, source)
    company = (user.get("company") or "").lstrip("@").strip()
    if company:
        graph.add_edge("person", name, "works_at", "company", company, source)
    blog = user.get("blog") or ""
    if blog.startswith("http"):
        from urllib.parse import urlparse
        host = urlparse(blog).netloc
        if host:
            graph.add_edge("account", f"github:{login}", "blog_on", "domain", host, source)
    return name


def collect_repo(graph, owner: str, repo: str, source: str = "",
                 commit_pages: int = 2, contributors_limit: int = 30,
                 delay: float = 0.4, seed_domains: set[str] | None = None) -> dict:
    """Deposit contributors/commit emails. If seed_domains given, emails
    off-seed are counted as noise_skipped and NOT deposited (the noise
    guard lives here, not just in the engine's page deposits)."""
    """Deposit repo, contributors, and commit-author emails. Returns stats."""
    stats = {"repo": f"{owner}/{repo}", "contributors": 0, "commit_emails": 0, "noise_skipped": 0, "errors": []}
    def _on_seed(email: str) -> bool:
        if not seed_domains:
            return True
        dom = email.partition("@")[2].lower()
        return any(dom == s or dom.endswith("." + s) for s in seed_domains)
    repo_label = f"github:{owner}/{repo}"
    graph.upsert_node("repo", repo_label, {"owner": owner, "name": repo})
    graph.add_edge("account", f"github:{owner}", "has_repo", "repo", repo_label, source)

    # contributors → people
    try:
        contribs = _api(f"/repos/{owner}/{repo}/contributors?per_page={contributors_limit}")
        time.sleep(delay)
        for c in contribs if isinstance(contribs, list) else []:
            login = c.get("login")
            if not login:
                continue
            person = _person_from_user(graph, {"login": login, "name": c.get("login")}, source or f"https://github.com/{owner}/{repo}/graphs/contributors")
            if person:
                graph.add_edge("person", person, "contributor_to", "repo", repo_label, source)
                stats["contributors"] += 1
                # profile enrichment bounded: unauthenticated API is ~60 req/hr per IP
                if stats["contributors"] <= 8:
                    try:
                        profile = _api(f"/users/{login}")
                        time.sleep(delay)
                        _person_from_user(graph, profile, source)
                    except Exception as e:  # noqa: BLE001 - profile fetch is best-effort (rate limits)
                        stats["errors"].append(f"user {login}: {type(e).__name__}")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"contributors: {type(e).__name__}: {e}")

    # commit authors → emails (the buried-address route)
    seen: set[tuple[str, str]] = set()
    for page in range(1, commit_pages + 1):
        try:
            commits = _api(f"/repos/{owner}/{repo}/commits?per_page=100&page={page}")
            time.sleep(delay)
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"commits p{page}: {type(e).__name__}")
            break
        if not isinstance(commits, list) or not commits:
            break
        for c in commits:
            author = ((c.get("commit") or {}).get("author") or {})
            email = (author.get("email") or "").lower()
            name = author.get("name") or ""
            if not email or "noreply.github.com" in email:
                continue
            key = (name, email)
            if key in seen:
                continue
            seen.add(key)
            if not _on_seed(email):
                stats["noise_skipped"] += 1
                continue
            person_name = name or c.get("author", {}).get("login", email)
            graph.add_edge("person", person_name, "authored_commit", "repo", repo_label,
                           f"https://github.com/{owner}/{repo}/commit/{c.get('sha','')}")
            graph.add_edge("person", person_name, "has_email", "email", email,
                           f"https://github.com/{owner}/{repo}/commit/{c.get('sha','')}")
            stats["commit_emails"] += 1
    return stats


def collect_org(graph, org: str, source: str = "", max_repos: int = 10,
                commit_pages: int = 2, delay: float = 0.4, seed_domains=None) -> dict:
    """Deposit org, its top repos (by stars), each repo's people/emails."""
    stats = {"org": org, "repos": [], "errors": []}
    graph.upsert_node("account", f"github:{org}", {"platform": "github", "role": "org"})
    try:
        repos = _api(f"/orgs/{org}/repos?per_page=30&sort=pushed")
        time.sleep(delay)
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"org repos: {type(e).__name__}: {e}")
        return stats
    repos = sorted(repos if isinstance(repos, list) else [], key=lambda r: -(r.get("stargazers_count") or 0))
    for r in repos[:max_repos]:
        name = r.get("name")
        if not name:
            continue
        st = collect_repo(graph, org, name, source=source or f"https://github.com/{org}",
                          commit_pages=commit_pages, delay=delay, seed_domains=seed_domains)
        stats["repos"].append(st)
    return stats


def collect_user(graph, login: str, source: str = "") -> dict:
    """Single user: profile → person/company/email/blog edges."""
    try:
        profile = _api(f"/users/{login}")
    except Exception as e:  # noqa: BLE001
        return {"login": login, "error": type(e).__name__}
    _person_from_user(graph, profile, source or f"https://github.com/{login}")
    return {"login": login, "ok": True}


def _git_log_authors(path, timeout: int = 180):
    """(author_name, author_email) -> commit count, from local git history."""
    import subprocess
    from collections import Counter

    out = subprocess.run(
        ["git", "-C", str(path), "log", "--all", "--format=%an%x1f%ae"],
        capture_output=True, text=True, timeout=timeout, check=False)
    counts: Counter = Counter()
    for line in (out.stdout or "").splitlines():
        if "\x1f" not in line:
            continue
        name, email = line.split("\x1f", 1)
        counts[(name.strip(), email.strip().lower())] += 1
    return counts


def _git_header_grep(path, timeout: int = 180):
    """Emails in file headers/comments at HEAD (Copyright/author lines)."""
    import subprocess

    pat = r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    out = subprocess.run(
        ["git", "-C", str(path), "grep", "-I", "-E", "-o", pat, "HEAD"],
        capture_output=True, text=True, timeout=timeout, check=False)
    hits = []
    for line in (out.stdout or "").splitlines()[:5000]:
        # git grep -o format: <path>:<match>  (path may contain ':' rarely; take last field)
        if ":" not in line:
            continue
        fpath, _, email = line.rpartition(":")
        hits.append((fpath, email.strip().lower()))
    return hits


def collect_local_repo(graph, path, label: str, source: str = "", header_sweep: bool = False, seed_domains=None) -> dict:
    """Mine a LOCAL git checkout: commit authors + optional header sweep.

    No GitHub API calls at all — this is the clone-first route that
    avoids hammering the unauthenticated API quota. Full history is
    scanned, so older personal addresses buried under name variants
    (the suchintansingh@ / sammy.sidhu@ pattern) are found too.
    """
    stats = {"repo": label, "commit_emails": 0, "header_emails": 0, "noise_skipped": 0, "errors": []}
    def _on_seed(email: str) -> bool:
        if not seed_domains:
            return True
        dom = email.partition("@")[2].lower()
        return any(dom == s or dom.endswith("." + s) for s in seed_domains)
    graph.upsert_node("repo", label, {})
    try:
        authors = _git_log_authors(path)
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"git log: {type(e).__name__}")
        return stats
    for (name, email), n in authors.items():
        if not email or "noreply.github.com" in email:
            continue
        if not _on_seed(email):
            stats["noise_skipped"] += 1
            continue
        person = name or email.split("@")[0]
        graph.add_edge("person", person, "authored_commit", "repo", label, source or str(path))
        graph.add_edge("person", person, "has_email", "email", email, source or str(path))
        stats["commit_emails"] += 1
    if header_sweep:
        try:
            for fpath, email in _git_header_grep(path):
                if "noreply.github.com" in email:
                    continue
                # same noise guard as commit mining: header sweeps harvest
                # demo fixtures (example.com/test/org addresses in test data)
                dom = email.partition("@")[2].lower()
                if dom in {"example.com", "example.test", "example.org", "example.net", "acme.com"} \
                        or dom.rsplit(".", 1)[-1] in {"example", "test", "invalid", "localhost"}:
                    stats["noise_skipped"] += 1
                    continue
                if not _on_seed(email):
                    stats["noise_skipped"] += 1
                    continue
                graph.add_edge("repo", label, "contains_email", "email", email, f"{label}:{fpath}")
                stats["header_emails"] += 1
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"header grep: {type(e).__name__}")
    return stats


def collect_repo_clone(graph, owner: str, repo: str, cleanup: bool = True,
                       header_sweep: bool = False, seed_domains=None) -> dict:
    """Clone one public repo (blobless for log mining) and mine it locally."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    label = f"github:{owner}/{repo}"
    base = Path(tempfile.mkdtemp(prefix=f"ghclone-{owner}-{repo}-"))
    dest = base / repo
    try:
        args = ["git", "clone", "-q"]
        if header_sweep:
            args += ["--depth", "1"]            # need blobs for grep
        else:
            args += ["--filter=blob:none", "--no-checkout"]  # log mining only, tiny
        args += [f"https://github.com/{owner}/{repo}.git", str(dest)]
        r = subprocess.run(args, capture_output=True, text=True, timeout=300, check=False)
        if r.returncode != 0:
            return {"repo": label, "errors": [f"clone failed rc={r.returncode} {(r.stderr or '')[:160]}"]}
        return collect_local_repo(graph, dest, label, source=f"https://github.com/{owner}/{repo}",
                                  header_sweep=header_sweep, seed_domains=seed_domains)
    finally:
        if cleanup:
            shutil.rmtree(base, ignore_errors=True)


def collect_org_clone(graph, org: str, max_repos: int = 5, cleanup: bool = True,
                      header_sweep: bool = False, seed_domains=None) -> dict:
    """ONE GitHub API call (repo listing), then clone-mining per repo.

    This is the anti-hammering path: commit emails come from local
    `git log`, never from per-commit API calls.
    """
    stats = {"org": org, "repos": [], "errors": []}
    graph.upsert_node("account", f"github:{org}", {"platform": "github", "role": "org"})
    try:
        repos = _api(f"/users/{org}/repos?per_page=100&sort=pushed")
    except Exception as e:  # noqa: BLE001
        stats["errors"].append(f"repo list: {type(e).__name__}")
        return stats
    repos = sorted(repos if isinstance(repos, list) else [], key=lambda r: -(r.get("stargazers_count") or 0))
    for r in repos[:max_repos]:
        name = r.get("name")
        if name:
            stats["repos"].append(collect_repo_clone(graph, org, name, cleanup=cleanup,
                                                      header_sweep=header_sweep, seed_domains=seed_domains))
    return stats


def account_type(login: str) -> str | None:
    """GitHub account type ('Organization' | 'User' | None on API failure)."""
    try:
        return _api(f"/users/{login}").get("type")
    except Exception:  # noqa: BLE001
        return None


def is_org(login: str) -> bool:
    return account_type(login) == "Organization"


def collect_org_mode(graph, org: str, mode: str = "api", **kwargs) -> dict:
    """Dispatch by mode: 'api' | 'clone' | 'both'. Both deposit into one graph."""
    out: dict = {"org": org, "mode": mode}
    if mode in ("api", "both"):
        out["api"] = collect_org(graph, org, seed_domains=kwargs.get("seed_domains"),
                                 **{k: v for k, v in kwargs.items()
                                    if k in ("max_repos", "commit_pages", "delay")})
    if mode in ("clone", "both"):
        sd = kwargs.get("seed_domains")
        out["clone"] = collect_org_clone(graph, org, seed_domains=sd,
                                         **{k: v for k, v in kwargs.items()
                                            if k in ("max_repos", "cleanup", "header_sweep")})
    return out


def orgs_from_links(links: list[str]) -> list[str]:
    """GitHub org logins mentioned in a page's outbound links."""
    out = []
    for h in links or []:
        m = re.match(r"https?://github\.com/([A-Za-z0-9_.-]+)/?", h or "")
        if m and m.group(1).lower() not in {"login", "signup", "features", "topics", "search", "orgs", "users"}:
            if m.group(1) not in out:
                out.append(m.group(1))
    return out
