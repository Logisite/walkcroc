"""Clone mine slice: full-clone mining with a mined-repos ledger."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import time
import urllib.parse
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

import httpx

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.scheduling import on_target
from walkcroc.slices.clone_mine.mine import mine_commits, mine_headers
from walkcroc.slices.clone_mine.webfallback import (
    download_repo_zip,
    list_org_repos_web,
    sweep_files,
)

_KNOWN_REPOS = {
    "Skyvern-AI": ["skyvern"],
    "Eventual-Inc": ["daft"],
    "canvas-org": ["meta-agent"],
}


def _mine_local(
    ctx: SliceContext,
    result: SliceResult,
    path: Path,
    label: str,
    source: str,
    git: str,
) -> None:
    ctx.graph.upsert_node("repo", label, {})
    mine_commits(ctx, result, path, label, source, git)
    mine_headers(ctx, result, path, label, source, git)


def _already_mined(ctx: SliceContext, label: str) -> bool:
    nid = ctx.graph.node_id("repo", label)
    if nid is None:
        return False
    node = ctx.graph.node(nid)
    return bool(node and node["props"].get("mined_at"))


def _list_org_repos(ctx: SliceContext, result: SliceResult, org: str) -> list[str]:
    url = f"{ctx.config.github_api_url}/users/{org}/repos?per_page=100&sort=pushed"
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        msg = f"refusing non-http GitHub endpoint: {url}"
        raise ValueError(msg)
    try:
        with httpx.Client(timeout=25) as client:
            resp = client.get(
                url, headers={"User-Agent": "Mozilla/5.0 (lead-research)"}
            )
            resp.raise_for_status()
            data: object = resp.json()
    except Exception as e:
        result.errors += 1
        ctx.log_failure("clone", url, f"{type(e).__name__}: {e}", domain=org)
        try:
            web_names = list_org_repos_web(ctx.config.github_web_url, org)
        except Exception:
            web_names = []
        if web_names:
            return web_names
        return list(_KNOWN_REPOS.get(org, []))
    repos: list[dict[str, Any]] = cast(
        list[dict[str, Any]], data if isinstance(data, list) else []
    )
    pairs: list[tuple[str, int]] = []
    for r in repos:
        name = r.get("name")
        stars = r.get("stargazers_count")
        if isinstance(name, str) and name:
            pairs.append((name, stars if isinstance(stars, int) else 0))
    pairs.sort(key=lambda p: -p[1])
    return [name for name, _stars in pairs]


def _kill_group(proc: subprocess.Popen[str], sig: signal.Signals) -> None:
    with suppress(ProcessLookupError):
        os.killpg(proc.pid, sig)


def _run_clone(ctx: SliceContext, git: str, url: str, dest: Path) -> tuple[int, str]:
    proc = subprocess.Popen(
        [git, "clone", "-q", url, str(dest)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    ctx.processes.add(proc)
    try:
        deadline = time.time() + 300
        while True:
            try:
                _out, err = proc.communicate(timeout=0.2)
            except subprocess.TimeoutExpired:
                if ctx.stop.is_set():
                    _kill_group(proc, signal.SIGTERM)
                    try:
                        proc.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        _kill_group(proc, signal.SIGKILL)
                        proc.communicate(timeout=5)
                    return -998, "stopped"
                if time.time() > deadline:
                    _kill_group(proc, signal.SIGKILL)
                    proc.communicate(timeout=5)
                    return -999, "timeout"
            else:
                return proc.returncode or 0, err or ""
    finally:
        ctx.processes.discard(proc)


def _clone_and_mine(
    ctx: SliceContext, result: SliceResult, org: str, repo: str, git: str
) -> None:
    label = f"github:{org}/{repo}"
    if _already_mined(ctx, label):
        result.skipped += 1
        return
    dest = ctx.out_dir / "clones" / org / repo
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://github.com/{org}/{repo}.git"
    rc, err = _run_clone(ctx, git, url, dest)
    page_url = f"https://github.com/{org}/{repo}"
    if rc != 0:
        result.errors += 1
        ctx.log_failure(
            "clone",
            url,
            f"clone rc={rc}: {err[:160]}",
            domain=org,
        )
        if download_repo_zip(ctx.config.github_web_url, org, repo, dest):
            _mine_zip(ctx, result, org, repo, label, page_url, dest)
        return
    _mine_local(ctx, result, dest, label, page_url, git)
    ctx.graph.upsert_node("repo", label, {"mined_at": time.time()})
    if not getattr(ctx.config, "keep_clones", False):
        shutil.rmtree(dest, ignore_errors=True)


def _mine_zip(
    ctx: SliceContext,
    result: SliceResult,
    org: str,
    repo: str,
    label: str,
    page_url: str,
    dest: Path,
) -> None:
    ctx.graph.upsert_node(
        "repo", label, {"mined_at": time.time(), "via": "web_zip", "page_url": page_url}
    )
    for _fpath, email in sweep_files(dest):
        if "noreply.github.com" in email or not on_target(email, ctx.seeds):
            result.skipped += 1
            continue
        if ctx.deposit_email(email, page_url):
            result.emails += 1
        else:
            result.skipped += 1
    if not getattr(ctx.config, "keep_clones", False):
        shutil.rmtree(dest, ignore_errors=True)


def collect(ctx: SliceContext) -> SliceResult:
    result = SliceResult()
    git = shutil.which("git")
    if git is None:
        ctx.log_failure("clone", "", "git executable not found")
        result.errors += 1
        return result
    for org in list(getattr(ctx.config, "clone_orgs", []) or []):
        if ctx.stop.is_set():
            break
        local = Path(org).expanduser()
        if local.is_dir():
            label = f"local:{local.name}"
            if _already_mined(ctx, label):
                result.skipped += 1
                continue
            _mine_local(ctx, result, local, label, str(local), git)
            ctx.graph.upsert_node("repo", label, {"mined_at": time.time()})
            continue
        for repo in _list_org_repos(ctx, result, org)[: ctx.config.clone_max_repos]:
            if ctx.stop.is_set():
                break
            _clone_and_mine(ctx, result, org, repo, git)
    return result


def _mine_one(ctx: SliceContext, local: Path, git: str) -> SliceResult:
    result = SliceResult()
    label = f"local:{local.name}"
    if _already_mined(ctx, label):
        result.skipped += 1
        return result
    _mine_local(ctx, result, local, label, str(local), git)
    ctx.graph.upsert_node("repo", label, {"mined_at": time.time()})
    return result


def _clone_one(ctx: SliceContext, org: str, repo: str, git: str) -> SliceResult:
    result = SliceResult()
    _clone_and_mine(ctx, result, org, repo, git)
    return result


def quanta(
    ctx: SliceContext, orgs: list[str] | None = None
) -> Iterator[tuple[str, Callable[[], SliceResult]]]:
    git = shutil.which("git")
    if git is None:

        def _missing() -> SliceResult:
            failed = SliceResult()
            ctx.log_failure("clone", "", "git executable not found")
            failed.errors += 1
            return failed

        yield "clone", _missing
        return
    wanted = (
        orgs if orgs is not None else list(getattr(ctx.config, "clone_orgs", []) or [])
    )
    for org in wanted:
        local = Path(org).expanduser()
        if local.is_dir():
            yield "clone", (lambda loc=local: _mine_one(ctx, loc, git))
            continue
        listing = SliceResult()
        repos = _list_org_repos(ctx, listing, org)[: ctx.config.clone_max_repos]
        for repo in repos:
            yield "clone", (lambda o=org, r=repo: _clone_one(ctx, o, r, git))
