"""HN slice: comment deposits through the account edge, generic filtered."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.slices.registry import run_slices


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = {
            "hits": [
                {
                    "author": "alicehn",
                    "comment_text": "reach bob@fixture.dev or info@fixture.dev",
                    "objectID": "42",
                }
            ]
        }
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *args: object) -> None:
        pass


def test_hn_deposits_named_and_filters_generic(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        cfg = CrawlConfig(
            out_dir=tmp_path,
            intel_hn=True,
            hn_base_url=f"http://127.0.0.1:{port}/api/v1",
        )
        ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
        results = run_slices(ctx, ["hn"])
        assert results["hn"].emails == 1
        assert results["hn"].errors == 0
        assert ctx.graph.node_id("email", "bob@fixture.dev") is not None
        assert ctx.graph.node_id("email", "info@fixture.dev") is None
        acct = ctx.graph.node_id("account", "hn:alicehn")
        assert acct is not None
        labels = [n["label"] for n in ctx.graph.neighbors(acct, rel="has_email")]
        assert labels == ["bob@fixture.dev"], labels
        ctx.frontier.close()
        ctx.graph.close()
    finally:
        srv.shutdown()
