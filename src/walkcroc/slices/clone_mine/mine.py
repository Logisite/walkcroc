"""Deposit loops for commit authors and header hits."""

from __future__ import annotations

from pathlib import Path

from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.kernel.scheduling import on_target
from walkcroc.slices.clone_mine.commits import git_log_authors
from walkcroc.slices.clone_mine.headers import git_header_grep


def mine_commits(
    ctx: SliceContext,
    result: SliceResult,
    path: Path,
    label: str,
    source: str,
    git: str,
) -> None:
    try:
        authors = git_log_authors(path, git)
    except Exception as e:
        result.errors += 1
        ctx.log_failure(
            "clone", source, f"git log: {type(e).__name__}: {e}", domain=label
        )
        return
    for name, email in authors:
        if not email or "noreply.github.com" in email:
            continue
        if not on_target(email, ctx.seeds):
            result.skipped += 1
            continue
        person = name or email.split("@")[0]
        if ctx.deposit_email(email, source, person=person):
            ctx.graph.add_edge(
                "person", person, "authored_commit", "repo", label, source
            )
            result.emails += 1
        else:
            result.skipped += 1


def mine_headers(
    ctx: SliceContext,
    result: SliceResult,
    path: Path,
    label: str,
    source: str,
    git: str,
) -> None:
    try:
        hits = git_header_grep(path, git)
    except Exception as e:
        result.errors += 1
        ctx.log_failure(
            "clone", source, f"header grep: {type(e).__name__}: {e}", domain=label
        )
        return
    for _fpath, email in hits:
        if "noreply.github.com" in email or not on_target(email, ctx.seeds):
            result.skipped += 1
            continue
        if ctx.deposit_email(email, source):
            result.emails += 1
        else:
            result.skipped += 1
