"""Seed discovery: real registration, provenance and per-source stats."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from sqlalchemy import select

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.graph.models import Edge
from walkcroc.slices.seed_discovery import collect, quanta
from walkcroc.slices.seed_discovery.register import register_candidates


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.startswith("/search/repositories"):
            body = json.dumps(
                {
                    "items": [
                        {
                            "owner": {"type": "Organization"},
                            "homepage": "https://cowork.inc",
                        },
                        {
                            "owner": {"type": "Organization"},
                            "homepage": "https://motionsites.ai/about",
                        },
                        {
                            "owner": {"type": "User"},
                            "homepage": "https://personal.dev",
                        },
                        {
                            "owner": {"type": "Organization"},
                            "homepage": "https://cowork.inc/team",
                        },
                        {
                            "owner": {"type": "Organization"},
                            "homepage": "https://alice.github.io/project",
                        },
                        {
                            "owner": {"type": "Organization"},
                            "homepage": "https://x.com/someone",
                        },
                    ]
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


def test_github_repos_registers_only_org_candidates_with_provenance(
    tmp_path: Path,
) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    cfg = CrawlConfig(
        out_dir=tmp_path,
        github_api_url=f"http://127.0.0.1:{port}",
        github_org_owners_only=True,
    )
    ctx = build_context(tmp_path, {"seed.dev"}, cfg)
    try:
        assert [n for n, _f in quanta(ctx)] == ["seeds:github_repos"]
        result = collect(ctx)
        assert result.errors == 0
        assert ctx.frontier.known_domain("cowork.inc")
        assert ctx.frontier.known_domain("motionsites.ai")
        assert not ctx.frontier.known_domain("personal.dev")
        assert not ctx.frontier.known_domain("alice.github.io")
        assert not ctx.frontier.known_domain("x.com")

        with ctx.graph.transaction() as session:
            rows = session.execute(
                select(Edge.rel, Edge.source)
                .where(Edge.dst == ctx.graph.node_id("domain", "cowork.inc"))
            ).all()
        assert any(
            rel == "discovered_via" and f"127.0.0.1:{port}" in str(source)
            for rel, source in rows
        )
        stats = ctx.metrics["seed_sources"]["github_repos"]
        assert stats["considered"] == 3  # org-owned, non-hosted homepages
        assert stats["accepted"] == 2
        assert stats["rejected"]["known"] == 1
        assert stats["rejected"]["denylisted"] == 0  # filtered before consideration
        assert stats["duration_s"] >= 0

        events = [
            json.loads(line)
            for line in (tmp_path / "events.jsonl").read_text().splitlines()
            if line.strip()
        ]
        discovered = [e for e in events if e.get("event") == "seed.discovered"]
        assert len(discovered) == 2
        assert all("source_domain" in e and "rejected" in e for e in discovered)
    finally:
        ctx.close()
        srv.shutdown()


def test_register_candidates_caps_and_stats(tmp_path: Path) -> None:
    ctx = build_context(tmp_path, {"seed.dev"}, CrawlConfig(out_dir=tmp_path))
    try:
        count = register_candidates(
            ctx,
            ["https://a.example", "https://b.example", "https://c.example"],
            via="fixture",
            source_url="https://fixture.example/feed",
            max_total=2,
        )
        assert count == 2
        assert ctx.frontier.known_domain("a.example")
        assert ctx.frontier.known_domain("b.example")
        assert not ctx.frontier.known_domain("c.example")
        stats = ctx.metrics["seed_sources"]["fixture"]
        assert stats["considered"] == 3
        assert stats["accepted"] == 2
        assert stats["rejected"]["cap"] == 1
    finally:
        ctx.close()


class _CTHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(
            json.dumps(
                {
                    "certificates": [
                        {"name": "startup-a.ai"},
                        {"name": "*.startup-a.ai"},
                        {"name": "amazonaws.com"},
                        {"name": "oc-test.com"},
                    ]
                }
            ).encode()
        )

    def log_message(self, *args: object) -> None:
        pass


def test_ct_feed_registers_validated_domain_with_stats(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _CTHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    cfg = CrawlConfig(
        out_dir=tmp_path,
        seed_discovery_sources=["ct_feed"],
        seeds_ct_base_url=f"http://127.0.0.1:{port}/api/feed",
        seeds_ct_validate=False,
    )
    ctx = build_context(tmp_path, {"seed.dev"}, cfg)
    try:
        result = collect(ctx)
        assert result.errors == 0
        assert ctx.frontier.known_domain("startup-a.ai")
        assert not ctx.frontier.known_domain("amazonaws.com")
        stats = ctx.metrics["seed_sources"]["ct_feed"]
        assert stats["considered"] == 4
        assert stats["accepted"] == 1
        assert stats["rejected"]["known"] == 1
        assert stats["rejected"]["denylisted"] >= 1
    finally:
        ctx.close()
        srv.shutdown()
