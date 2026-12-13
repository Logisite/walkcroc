"""HTTP walk slice: pass-1 budget/resume, browser queueing, deepen."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import SliceContext
from walkcroc.slices.registry import run_slices

PAGES = {
    "/": (
        '<html><body><a href="/about">a</a> <a href="/branch">b</a> '
        '<a href="/jsapp">j</a></body></html>'
    ),
    "/about": '<html><body>alice@fixture.dev <a href="/team">t</a></body></html>',
    "/team": "<html><body>lead bob@fixture.dev</body></html>",
    "/branch": '<html><body><a href="/branch/deep">d</a></body></html>',
    "/branch/deep": '<html><body><a href="/branch/deep/deeper">d</a></body></html>',
    "/branch/deep/deeper": "<html><body>deep carol@fixture.dev</body></html>",
    "/jsapp": '<html><body><script src="/app.js"></script></body></html>',
    "/app.js": "document.body.textContent='erin@fixture.dev'",
}
EMPTY_PAGES = {
    "/": "<html><body>plain page with no addresses anywhere in the text</body></html>"
}


def _make_handler(
    pages: dict[str, str], hits: list[str]
) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(self.path)
            body = pages.get(self.path)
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

    return _Handler


def _site(pages: dict[str, str], hits: list[str]) -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(pages, hits))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"127.0.0.1:{srv.server_address[1]}"


def _found(ctx: SliceContext, domain: str = "fixture.dev") -> set[str]:
    return {e["email"] for e in ctx.graph.emails_for_domain(domain)}


def _cfg(
    tmp_path: Path,
    *,
    max_pages_per_domain: int = 25,
    max_depth: int = 3,
    deepen_pass: bool = True,
) -> CrawlConfig:
    return CrawlConfig(
        out_dir=tmp_path,
        http_lane=True,
        browser_lane=False,
        delay_seconds=0,
        max_pages_per_domain=max_pages_per_domain,
        max_depth=max_depth,
        deepen_pass=deepen_pass,
    )


def test_pass1_budget_cut_partial_resume_and_browser_queue(tmp_path: Path) -> None:
    srv, dom = _site(PAGES, [])
    try:
        cfg = _cfg(tmp_path, max_pages_per_domain=2, max_depth=3, deepen_pass=False)
        ctx = build_context(tmp_path, {dom}, cfg)
        first = run_slices(ctx, ["http"])["http"]
        assert first.pages == 2, first
        assert ctx.frontier.domain_status(dom) == "partial"
        assert ctx.frontier.queue_len(dom) >= 1
        assert "alice@fixture.dev" in _found(ctx)
        assert "bob@fixture.dev" not in _found(ctx)

        cfg.max_pages_per_domain = 25
        run_slices(ctx, ["http"])
        found = _found(ctx)
        assert {"bob@fixture.dev", "carol@fixture.dev"} <= found, found
        assert ctx.frontier.domain_status(dom) == "done"

        queue_lines = (tmp_path / "browser_queue.jsonl").read_text().splitlines()
        reasons = [json.loads(line)["reason"] for line in queue_lines if line.strip()]
        assert "js_empty_or_thin" in reasons, reasons
        ctx.frontier.close()
        ctx.graph.close()
    finally:
        srv.shutdown()


def test_deepen_finds_depth_email_and_skips_zero_yield(tmp_path: Path) -> None:
    srv, dom = _site(PAGES, [])
    empty_hits: list[str] = []
    srv2, dom2 = _site(EMPTY_PAGES, empty_hits)
    try:
        cfg = _cfg(tmp_path, max_pages_per_domain=25, max_depth=1, deepen_pass=True)
        ctx = build_context(tmp_path, {dom, dom2}, cfg)
        run_slices(ctx, ["http"])
        found = _found(ctx)
        assert "alice@fixture.dev" in found
        assert "bob@fixture.dev" in found, found
        assert "carol@fixture.dev" in found, found
        # zero-yield domain is done with no emails and was not reopened:
        # pass 1 hits are robots + sitemap + homepage (3); a deepen
        # reopen would add sitemap + homepage (>= 5 total).
        assert ctx.frontier.domain_status(dom2) == "done"
        assert len(empty_hits) <= 4, empty_hits
        ctx.frontier.close()
        ctx.graph.close()
    finally:
        srv.shutdown()
        srv2.shutdown()
