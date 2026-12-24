"""Browser slice: queue selection, drain BFS against a loopback fixture.

The drain and BFS tests drive a real Camoufox browser and skip
where Camoufox is not installed (local dev machine); the VM leg
runs them for real.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.slices.browser_walk.queue import merge_queue, prune_queue, select_targets
from walkcroc.slices.registry import run_slices


def test_select_targets_filters_assets_dead_and_dupes() -> None:
    lines = [
        json.dumps(
            {
                "domain": "a.dev",
                "url": "https://a.dev/logo.svg",
                "reason": "js_empty_or_thin",
            }
        ),
        json.dumps(
            {
                "domain": "a.dev",
                "url": "https://a.dev/gone",
                "reason": "fetch_failed:404",
            }
        ),
        json.dumps(
            {
                "domain": "a.dev",
                "url": "https://a.dev/app",
                "reason": "js_empty_or_thin",
            }
        ),
        json.dumps(
            {
                "domain": "a.dev",
                "url": "https://a.dev/app",
                "reason": "js_empty_or_thin",
            }
        ),
        json.dumps(
            {
                "domain": "a.dev",
                "url": "https://a.dev/help",
                "reason": "js_empty_or_thin",
            }
        ),
        "not json",
    ]
    targets, remaining, skipped_assets, skipped_dead = select_targets(lines, 1)
    assert [t["url"] for t in targets] == ["https://a.dev/app"]
    assert skipped_assets == 1
    assert skipped_dead == 1
    assert len(remaining) == 2


def test_merge_queue_drops_processed_keeps_new_appends() -> None:
    current = [
        json.dumps({"url": "https://a.dev/app"}),
        json.dumps({"url": "https://a.dev/new"}),
        "broken line",
    ]
    merged = merge_queue(current, {"https://a.dev/app"})
    assert merged == [json.dumps({"url": "https://a.dev/new"}), "broken line"]


def test_prune_queue_drops_dead_and_assets() -> None:
    live = json.dumps({"url": "https://a.dev/", "reason": "js_empty_or_thin"})
    asset = json.dumps({"url": "https://a.dev/logo.png", "reason": "js_thin"})
    gone = json.dumps({"url": "https://a.dev/gone", "reason": "fetch_failed:404"})
    auth = json.dumps({"url": "https://a.dev/private", "reason": "fetch_failed:401"})
    pruned = prune_queue([live, asset, gone, auth, "broken line"])
    assert pruned == [live, "broken line"]


def test_collect_with_empty_queue_is_noop(tmp_path: Path) -> None:
    cfg = CrawlConfig(out_dir=tmp_path, browser_lane=True)
    ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
    results = run_slices(ctx, ["browser"])
    assert results["browser"].pages == 0
    assert results["browser"].emails == 0
    assert results["browser"].errors == 0
    ctx.frontier.close()
    ctx.graph.close()


_PAGES = {
    "/": '<html><body><a href="/about">a</a> <a href="/jsapp">j</a></body></html>',
    "/about": '<html><body>alice@fixture.dev <a href="/team">t</a></body></html>',
    "/team": "<html><body>lead bob@fixture.dev</body></html>",
    "/jsapp": '<html><body><script src="/app.js"></script></body></html>',
    "/app.js": "document.body.textContent='erin@fixture.dev'",
    "/lazy": (
        "<html><body><div style='height:3000px'>top</div>"
        "<script>setTimeout(() => {"
        "document.body.insertAdjacentHTML('beforeend','<p>late@fixture.dev</p>');"
        "}, 900);</script>"
        "<script>addEventListener('scroll', () => {"
        "if (scrollY > 1000) document.body.insertAdjacentHTML("
        "'beforeend','<p>deep@fixture.dev</p>');"
        "});</script></body></html>"
    ),
}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = _PAGES.get(self.path)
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


def _browser_ready() -> bool:
    from walkcroc.slices.browser_walk import browser_ready

    return browser_ready()


@pytest.mark.skipif(
    not _browser_ready(),
    reason="browser binary not installed locally; VM leg runs it",
)
def test_drain_bfs_finds_js_and_depth_emails(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    dom = f"127.0.0.1:{port}"
    try:
        cfg = CrawlConfig(out_dir=tmp_path, browser_lane=True, browser_workers=1)
        ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
        ctx.frontier.append_browser_queue(
            {"domain": dom, "url": f"http://{dom}/", "reason": "js_empty_or_thin"}
        )
        result = run_slices(ctx, ["browser"])["browser"]
        assert result.errors == 0, result
        found = {e["email"] for e in ctx.graph.emails_for_domain("fixture.dev")}
        assert found == {
            "alice@fixture.dev",
            "bob@fixture.dev",
            "erin@fixture.dev",
        }, found
        rows = (tmp_path / "browser_results.jsonl").read_text().splitlines()
        assert len(rows) >= 3
        ctx.frontier.close()
        ctx.graph.close()
    finally:
        srv.shutdown()


@pytest.mark.skipif(
    not _browser_ready(),
    reason="browser binary not installed locally; VM leg runs it",
)
def test_settle_and_scroll_reach_lazy_emails(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    dom = f"127.0.0.1:{port}"
    try:
        cfg = CrawlConfig(out_dir=tmp_path, browser_lane=True, browser_workers=1)
        ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
        ctx.frontier.append_browser_queue(
            {"domain": dom, "url": f"http://{dom}/lazy", "reason": "js_empty_or_thin"}
        )
        result = run_slices(ctx, ["browser"])["browser"]
        assert result.errors == 0, result
        found = {e["email"] for e in ctx.graph.emails_for_domain("fixture.dev")}
        assert "late@fixture.dev" in found
        assert "deep@fixture.dev" in found
        ctx.frontier.close()
        ctx.graph.close()
    finally:
        srv.shutdown()
