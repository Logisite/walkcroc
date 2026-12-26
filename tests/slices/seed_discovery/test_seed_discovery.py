"""Seed discovery: real registration, provenance and per-source stats."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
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
                select(Edge.rel, Edge.source).where(
                    Edge.dst == ctx.graph.node_id("domain", "cowork.inc")
                )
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


def test_product_hunt_tokenless_and_tokened(tmp_path: Path) -> None:
    class _PH(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "data": {
                            "posts": {
                                "edges": [
                                    {
                                        "node": {
                                            "name": "Cool Startup",
                                            "website": "https://coolstartup.ai",
                                            "url": "https://www.producthunt.com/products/cool-startup",
                                        }
                                    }
                                ]
                            }
                        }
                    }
                ).encode()
            )

        def log_message(self, *args: object) -> None:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _PH)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    cfg = CrawlConfig(
        out_dir=tmp_path,
        seed_discovery_sources=["product_hunt"],
        seeds_product_hunt_base_url=f"http://127.0.0.1:{port}/graphql",
        seeds_validate=False,
    )
    ctx = build_context(tmp_path, {"seed.dev"}, cfg)
    try:
        result = collect(ctx)
        assert result.emails == 0
        assert '"via":"product_hunt"' in (tmp_path / "events.jsonl").read_text()
        cfg.seeds_product_hunt_token = os.environ.get("TEST_PH_TOKEN", "token")
        result = collect(ctx)
        assert result.errors == 0
        assert ctx.frontier.known_domain("coolstartup.ai")
        assert ctx.metrics["seed_sources"]["product_hunt"]["accepted"] == 1
    finally:
        ctx.close()
        srv.shutdown()


def test_formd_filters_funds_and_registers_validated_company(tmp_path: Path) -> None:
    class _EDGAR(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "hits": {
                            "hits": [
                                {
                                    "_source": {
                                        "display_names": [
                                            "Whitebox Arbitrage Fund LLC (CIK 1)",
                                            "Blue Anvil Robotics Inc. (CIK 2)",
                                        ]
                                    }
                                }
                            ]
                        }
                    }
                ).encode()
            )

        def log_message(self, *args: object) -> None:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _EDGAR)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    cfg = CrawlConfig(
        out_dir=tmp_path,
        seed_discovery_sources=["formd"],
        seeds_formd_base_url=f"http://127.0.0.1:{port}/search-index",
        seeds_formd_user_agent="walkcroc test contact@example.dev",
        seeds_formd_tlds=["com"],
        seeds_validate=False,
    )
    ctx = build_context(tmp_path, {"seed.dev"}, cfg)
    try:
        result = collect(ctx)
        assert result.errors == 0
        assert ctx.frontier.known_domain("blueanvilrobotics.com")
        assert not ctx.frontier.known_domain("whiteboxarbitragefund.com")
        assert ctx.metrics["seed_sources"]["formd"]["considered"] == 1
    finally:
        ctx.close()
        srv.shutdown()


def test_commoncrawl_streams_gzip_shard(tmp_path: Path) -> None:
    import gzip

    shard = gzip.compress(
        b'{"url":"https://newstartup.ai/about"}\n{"url":"https://www.bigcorp.com/"}\n'
    )

    class _CC(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/gzip")
            self.end_headers()
            self.wfile.write(shard)

        def log_message(self, *args: object) -> None:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _CC)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    cfg = CrawlConfig(
        out_dir=tmp_path,
        seed_discovery_sources=["commoncrawl"],
        seeds_commoncrawl_base_url=f"http://127.0.0.1:{port}/cdx-00000.gz",
        seeds_validate=False,
    )
    ctx = build_context(tmp_path, {"seed.dev"}, cfg)
    try:
        result = collect(ctx)
        assert result.errors == 0
        assert ctx.frontier.known_domain("newstartup.ai")
        assert not ctx.frontier.known_domain("bigcorp.com")
        assert ctx.metrics["seed_sources"]["commoncrawl"]["accepted"] == 1
    finally:
        ctx.close()
        srv.shutdown()


def test_job_boards_registers_from_board_absolute_url(tmp_path: Path) -> None:
    class _Board(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {"jobs": [{"absolute_url": "https://acme.ai/jobs/1"}]}
                ).encode()
            )

        def log_message(self, *args: object) -> None:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Board)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    cfg = CrawlConfig(
        out_dir=tmp_path,
        seed_discovery_sources=[],
        seeds_job_board_slugs=[f"greenhouse:acme-{port}"],
    )
    ctx = build_context(tmp_path, {"seed.dev"}, cfg)
    try:
        from walkcroc.slices.seed_discovery import job_boards

        original = httpx.Client.get

        def patched_get(
            self: httpx.Client, url: str, *args: object, **kwargs: object
        ) -> httpx.Response:
            target = f"http://127.0.0.1:{port}/jobs"
            return original(self, target, *args, **kwargs)

        httpx.Client.get = patched_get
        try:
            result = job_boards.collect(ctx)
        finally:
            httpx.Client.get = original
        assert result.errors == 0
        assert result.emails == 1
        assert ctx.frontier.known_domain("acme.ai")
    finally:
        ctx.close()
        srv.shutdown()
