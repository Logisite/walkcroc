"""DNS pilot slice: registry wiring, deposit scoping, failure log.

The DNS-over-HTTPS endpoint is a loopback fixture server; graph
and frontier are real temp-file adapters. No fake ports.
"""

import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.graphdb import GraphDB
from walkcroc.slices.registry import enabled_slices, run_slices


class _DnsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        name = (q.get("name") or [""])[0]
        rtype = (q.get("type") or [""])[0]
        if name in ("bad.dev", "_dmarc.bad.dev"):
            self.send_response(500)
            self.end_headers()
            return
        answer = []
        if name == "_dmarc.fixture.dev" and rtype == "TXT":
            answer = [
                {
                    "data": (
                        '"v=DMARC1; rua=mailto:alice@fixture.dev,'
                        'mailto:dmarc@fixture.dev,mailto:postmaster@fixture.dev"'
                    )
                }
            ]
        elif name == "fixture.dev" and rtype == "MX":
            answer = [{"data": "10 mx.fixture.dev."}]
        body = json.dumps({"Answer": answer}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


def _emails(graph: GraphDB) -> set[str]:
    return {e["email"] for e in graph.emails_for_domain("fixture.dev")}


def test_dns_pilot_end_to_end(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _DnsHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        cfg = CrawlConfig(
            out_dir=tmp_path,
            intel_dns=True,
            browser_lane=False,
            dns_base_url=f"http://127.0.0.1:{port}/resolve",
        )
        assert enabled_slices(cfg) == ["dns"]
        ctx = build_context(tmp_path, {"fixture.dev", "bad.dev"}, cfg)
        results = run_slices(ctx)

        assert results["dns"].emails == 1
        assert results["dns"].errors == 2
        emails = _emails(ctx.graph)
        assert emails == {"alice@fixture.dev"}, emails

        did = ctx.graph.node_id("domain", "fixture.dev")
        hosted = [
            n["label"]
            for n in ctx.graph.neighbors(did, rel="mail_hosted_by")
            if n["kind"] == "domain"
        ]
        assert hosted == ["mx.fixture.dev"], hosted

        failures = [
            json.loads(line)
            for line in (tmp_path / "failures.jsonl").read_text().splitlines()
            if line.strip()
        ]
        bad = [f for f in failures if f["domain"] == "bad.dev"]
        assert len(bad) == 2
        assert all(f["lane"] == "dns" and f["attempt"] == 1 for f in bad)
        ctx.frontier.close()
        ctx.graph.close()
    finally:
        srv.shutdown()


def test_dns_disabled_by_config(tmp_path: Path) -> None:
    cfg = CrawlConfig(out_dir=tmp_path, intel_dns=False, browser_lane=False)
    assert enabled_slices(cfg) == []
