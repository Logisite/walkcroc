"""Acceptance harness: sister-tree behaviour against a loopback fixture.

Drives the walkcroc slices through real collapsed cycles (bootstrap
run_cycle) against a loopback site, asserting the behaviours the
rewrite must preserve: pass-1 finds, budget cut leaving durable
queued branches, resume draining them, browser queueing and drain,
and deepen finds. No deployed-package paths are involved. The
browser render leg runs only where Camoufox is installed.
"""

import importlib.util
import json
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from walkcroc.bootstrap import build_context, run_cycle
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graphdb import GraphDB
from walkcroc.slices.registry import run_slices

PAGES = {
    "/": (
        '<html><body><a href="/about">a</a> <a href="/branch">b</a> '
        '<a href="/jsapp">j</a></body></html>'
    ),
    "/about": '<html><body>alice@fixture.dev <a href="/team">t</a></body></html>',
    "/team": "<html><body>lead bob@fixture.dev</body></html>",
    "/branch": '<html><body><a href="/branch/deep">deep</a></body></html>',
    "/branch/deep": '<html><body><a href="/branch/deep/deeper">d</a></body></html>',
    "/branch/deep/deeper": "<html><body>deep carol@fixture.dev</body></html>",
    "/jsapp": '<html><body><script src="/app.js"></script></body></html>',
    "/app.js": "document.body.textContent='erin@fixture.dev'",
}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = PAGES.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args: object) -> None:
        pass


def _site() -> tuple[ThreadingHTTPServer, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def _cfg(out: Path, max_pages: int, deepen: bool) -> CrawlConfig:
    return CrawlConfig(
        out_dir=out,
        http_lane=True,
        browser_lane=False,
        max_pages_per_domain=max_pages,
        max_depth=3,
        delay_seconds=0,
        deepen_pass=deepen,
    )


def _emails(out: Path) -> set[str]:
    graph = GraphDB(out / "graph.db")
    try:
        return {e["email"] for e in graph.emails_for_domain("fixture.dev")}
    finally:
        graph.close()


def _status(out: Path, dom: str) -> str:
    frontier = Frontier(out / "frontier.db")
    try:
        status = frontier.domain_status(dom)
        queued = frontier.queue_len(dom)
    finally:
        frontier.close()
    if status == "done":
        return "done"
    return "partial" if queued > 0 else "pending"


def _queue_len(out: Path, dom: str) -> int:
    frontier = Frontier(out / "frontier.db")
    try:
        return frontier.queue_len(dom)
    finally:
        frontier.close()


def test_budget_cut_partial_resume_and_browser_queue() -> None:
    srv, port = _site()
    dom = f"127.0.0.1:{port}"
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            cfg = _cfg(out, max_pages=2, deepen=False)
            stats = run_cycle(out, {dom}, cfg, names=["http"])
            assert {"emails", "pages", "domains", "graph", "frontier"} <= set(stats)
            assert stats["pages"] == 2, stats
            assert _status(out, dom) == "partial"
            assert _queue_len(out, dom) >= 1
            assert "alice@fixture.dev" in _emails(out)
            for _cycle in range(3):
                run_cycle(out, {dom}, cfg, names=["http"])
                if _status(out, dom) == "done":
                    break
            found = _emails(out)
            assert "bob@fixture.dev" in found, found
            assert "carol@fixture.dev" in found, found
            assert _status(out, dom) == "done"
            assert _queue_len(out, dom) == 0
            queue_file = out / "browser_queue.jsonl"
            assert queue_file.exists()
            assert "jsapp" in queue_file.read_text()
    finally:
        srv.shutdown()


def test_deepen_finds_depth_email() -> None:
    srv, port = _site()
    dom = f"127.0.0.1:{port}"
    try:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            run_cycle(out, {dom}, _cfg(out, 2, True), names=["http"])
            baseline = json.loads(
                (Path(__file__).parent / "expected-baseline.json").read_text()
            )
            assert _emails(out) == set(baseline["deepen_emails"]), _emails(out)
    finally:
        srv.shutdown()


def test_browser_leg_when_camoufox_present(tmp_path: Path) -> None:
    if importlib.util.find_spec("camoufox") is None or (
        importlib.util.find_spec("camoufox.sync_api") is None
    ):
        pytest.skip("camoufox not installed in this environment")
    srv, port = _site()
    dom = f"127.0.0.1:{port}"
    try:
        cfg = _cfg(tmp_path, max_pages=10, deepen=False)
        cfg.browser_lane = True
        cfg.browser_workers = 1
        ctx = build_context(tmp_path, {dom}, cfg)
        run_slices(ctx, ["http"])
        run_slices(ctx, ["browser"])
        recs = [
            json.loads(line)
            for line in (tmp_path / "browser_results.jsonl").read_text().splitlines()
            if line.strip()
        ]
        assert any("erin@fixture.dev" in (r.get("emails") or []) for r in recs), recs
        ctx.frontier.append_browser_queue(
            {
                "domain": dom,
                "url": "http://127.0.0.1:1/dead",
                "reason": "js_empty_or_thin",
            }
        )
        run_slices(ctx, ["browser"])
        ctx.close()
        failures = [
            json.loads(line)
            for line in (tmp_path / "failures.jsonl").read_text().splitlines()
            if line.strip()
        ]
        dead_failures = [f for f in failures if "/dead" in f.get("url", "")]
        assert [f["attempt"] for f in dead_failures] == [1, 2], dead_failures
        assert all(f["lane"] == "browser" and f.get("error") for f in dead_failures)
    finally:
        srv.shutdown()
