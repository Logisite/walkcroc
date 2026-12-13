"""Clone mine slice: local repo mining and the mined-repos ledger."""

import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.slices.clone_mine import _run_clone
from walkcroc.slices.registry import run_slices


def _origin(root: Path) -> Path:
    git = shutil.which("git")
    if git is None:
        msg = "git executable not found for clone fixture"
        raise RuntimeError(msg)
    origin = root / "origin"
    origin.mkdir()
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Dave Dev",
        "GIT_AUTHOR_EMAIL": "dave@fixture.dev",
        "GIT_COMMITTER_NAME": "Dave Dev",
        "GIT_COMMITTER_EMAIL": "dave@fixture.dev",
    }
    (origin / "a.py").write_text("# Copyright Carol <carol@fixture.dev>\nprint(1)\n")
    subprocess.run([git, "init", "-q", "."], cwd=origin, env=env, check=True)
    subprocess.run([git, "add", "."], cwd=origin, env=env, check=True)
    subprocess.run([git, "commit", "-qm", "init"], cwd=origin, env=env, check=True)
    return origin


def test_clone_slice_mines_local_repo_and_skips_second_run() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        origin = _origin(root)
        cfg = CrawlConfig(out_dir=root, clone_lane=True, clone_orgs=[str(origin)])
        ctx = build_context(root, {"fixture.dev"}, cfg)
        first = run_slices(ctx, ["clone"])["clone"]
        assert first.errors == 0, first
        deposited = {e["email"] for e in ctx.graph.emails_for_domain("fixture.dev")}
        assert deposited == {"carol@fixture.dev", "dave@fixture.dev"}, deposited

        second = run_slices(ctx, ["clone"])["clone"]
        assert second.emails == 0
        assert second.skipped >= 1
        ctx.frontier.close()
        ctx.graph.close()


def test_clone_child_is_registered_and_terminated_on_stop(tmp_path: Path) -> None:
    shim = tmp_path / "git"
    shim.write_text("#!/bin/sh\nsleep 30\n")
    shim.chmod(0o755)
    cfg = CrawlConfig(out_dir=tmp_path, clone_lane=True)
    ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
    outcome: dict[str, object] = {}

    def run() -> None:
        outcome["result"] = _run_clone(
            ctx, str(shim), "https://example.invalid/x.git", tmp_path / "dest"
        )

    worker = threading.Thread(target=run)
    worker.start()
    deadline = time.time() + 10
    while not ctx.processes and time.time() < deadline:
        time.sleep(0.05)
    assert ctx.processes, "clone child was never registered in ctx.processes"
    ctx.stop.set()
    worker.join(timeout=15)
    assert not worker.is_alive()
    assert outcome["result"] == (-998, "stopped"), outcome
    assert ctx.processes == set()
    ctx.frontier.close()
    ctx.graph.close()
