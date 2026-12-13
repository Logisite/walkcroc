"""Quanta: crash isolation per piece, HTTP incremental, clone per-repo."""

import os
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from walkcroc.bootstrap import build_context, run_cycle
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import SliceContext, SliceResult
from walkcroc.slices.clone_mine import quanta as clone_quanta
from walkcroc.slices.http_walk.quanta import quanta as http_quanta
from walkcroc.slices.registry import SLICES, SliceEntry


def _fake_quanta(
    calls: list[int],
) -> Callable[[SliceContext], Iterator[tuple[str, Callable[[], SliceResult]]]]:
    def gen(ctx: SliceContext) -> Iterator[tuple[str, Callable[[], SliceResult]]]:
        del ctx

        def ok1() -> SliceResult:
            calls.append(1)
            return SliceResult(emails=1)

        def boom() -> SliceResult:
            calls.append(2)
            msg = "quantum exploded"
            raise RuntimeError(msg)

        def ok3() -> SliceResult:
            calls.append(3)
            return SliceResult(pages=2)

        yield "fake", ok1
        yield "fake", boom
        yield "fake", ok3

    return gen


def test_crashing_quantum_returns_piece_and_cycle_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def fake_collect(ctx: SliceContext) -> SliceResult:
        del ctx
        return SliceResult()

    monkeypatch.setitem(
        SLICES, "fake", SliceEntry(fake_collect, None, _fake_quanta(calls))
    )
    stats = run_cycle(tmp_path, {"fixture.dev"}, names=["fake"])
    assert calls == [1, 2, 3]
    assert stats["emails"] == 1
    assert stats["pages"] == 2
    assert (tmp_path / "state.json").exists()
    failures = (tmp_path / "failures.jsonl").read_text()
    assert "quantum failed" in failures


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"<html><body>alice@fixture.dev</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


def test_http_quanta_run_one_domain_at_a_time(tmp_path: Path) -> None:
    servers: list[ThreadingHTTPServer] = []
    domains: list[str] = []
    try:
        for _i in range(2):
            srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            servers.append(srv)
            domains.append(f"127.0.0.1:{srv.server_address[1]}")
        cfg = CrawlConfig(
            out_dir=tmp_path, http_lane=True, browser_lane=False, delay_seconds=0
        )
        ctx = build_context(tmp_path, set(domains), cfg)
        pieces = list(http_quanta(ctx))
        assert len(pieces) >= 2
        first_result = pieces[0][1]()
        assert first_result.pages >= 1
        statuses = {d: ctx.frontier.domain_status(d) for d in domains}
        assert sorted(statuses.values()) == ["done", "pending"], statuses
        ctx.close()
    finally:
        for srv in servers:
            srv.shutdown()


def test_clone_quanta_one_repo_piece(tmp_path: Path) -> None:
    git = shutil.which("git")
    assert git is not None
    origin = tmp_path / "origin"
    origin.mkdir()
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Dave Dev",
        "GIT_AUTHOR_EMAIL": "dave@fixture.dev",
        "GIT_COMMITTER_NAME": "Dave Dev",
        "GIT_COMMITTER_EMAIL": "dave@fixture.dev",
    }
    (origin / "a.py").write_text("print(1)\n", encoding="utf-8")
    subprocess.run([git, "init", "-q", "."], cwd=origin, env=env, check=True)
    subprocess.run([git, "add", "."], cwd=origin, env=env, check=True)
    subprocess.run([git, "commit", "-qm", "init"], cwd=origin, env=env, check=True)
    cfg = CrawlConfig(out_dir=tmp_path, clone_lane=True, clone_orgs=[str(origin)])
    ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
    pieces = list(clone_quanta(ctx))
    assert len(pieces) == 1
    result = pieces[0][1]()
    assert result.emails >= 1
    found = {e["email"] for e in ctx.graph.emails_for_domain("fixture.dev")}
    assert "dave@fixture.dev" in found
    ctx.close()
