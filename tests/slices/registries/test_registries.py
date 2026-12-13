"""Registries slice: maintainer deposits scoped to the seed domain."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.slices.registry import run_slices


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/-/v1/search"):
            body = {
                "objects": [
                    {
                        "package": {
                            "name": "fixture-pkg",
                            "links": {"npm": "https://npm.example/fixture-pkg"},
                            "maintainers": [
                                {"name": "Alice A", "email": "alice@fixture.dev"},
                                {"name": "Bot", "email": "bot@other.dev"},
                            ],
                        }
                    }
                ]
            }
        elif self.path.startswith("/pypi/fixture/json"):
            body = {"info": {"author_email": "Carol <carol@fixture.dev>"}}
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *args: object) -> None:
        pass


def test_registries_deposit_seed_maintainers_only(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        cfg = CrawlConfig(
            out_dir=tmp_path,
            intel_registries=True,
            npm_base_url=f"http://127.0.0.1:{port}",
            pypi_base_url=f"http://127.0.0.1:{port}",
        )
        ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
        results = run_slices(ctx, ["registries"])
        assert results["registries"].emails == 2
        assert results["registries"].skipped >= 1
        assert results["registries"].errors == 0
        deposited = {e["email"] for e in ctx.graph.emails_for_domain("fixture.dev")}
        assert deposited == {"alice@fixture.dev", "carol@fixture.dev"}, deposited
        assert ctx.graph.node_id("email", "bot@other.dev") is None
        ctx.frontier.close()
        ctx.graph.close()
    finally:
        srv.shutdown()
