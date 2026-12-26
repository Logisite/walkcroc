"""Cross-domain link seeding: registration, edge provenance, caps, denylist."""

import json
import re
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.scheduling.domains import registrable_domain
from walkcroc.slices.http_walk.seeds import seed_from_links
from walkcroc.slices.registry import run_slices

PRIORITY = re.compile(CrawlConfig().follow_priority_re)

HOME_LINKS = (
    '<a href="https://other.example/team">t</a> '
    '<a href="https://sub.other.example/about">a</a> '
    '<a href="https://www.google.com/about">g</a> '
    '<a href="https://unrelated.example/pricing">p</a> '
    '<a href="https://second.example/blog">b</a>'
)


def _serve(page: str) -> tuple[ThreadingHTTPServer, str]:
    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            body = page if self.path == "/" else "<html><body>ok</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args: object) -> None:
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"127.0.0.1:{srv.server_address[1]}"


def _cfg(tmp_path: Path, **overrides: object) -> CrawlConfig:
    cfg = CrawlConfig(
        out_dir=tmp_path,
        http_lane=True,
        browser_lane=False,
        delay_seconds=0,
        max_pages_per_domain=5,
        max_depth=1,
        deepen_pass=False,
    )
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def _edges(tmp_path: Path) -> list[tuple[str, str, str, str]]:
    conn = sqlite3.connect(tmp_path / "graph.db")
    try:
        rows = conn.execute(
            "SELECT s.label, e.rel, d.label, e.source FROM edges e "
            "JOIN nodes s ON s.id = e.src JOIN nodes d ON d.id = e.dst "
            "WHERE e.rel = 'links_to'"
        ).fetchall()
    finally:
        conn.close()
    return [(str(a), str(b), str(c), str(d)) for a, b, c, d in rows]


def _events(tmp_path: Path) -> list[dict[str, object]]:
    path = tmp_path / "events.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text().splitlines()
        if line.strip() and json.loads(line).get("event") == "seed.discovered"
    ]


def test_page_link_registers_pending_domain_with_provenance(tmp_path: Path) -> None:
    srv, dom = _serve(f"<html><body>{HOME_LINKS}</body></html>")
    try:
        ctx = build_context(tmp_path, {dom}, _cfg(tmp_path))
        run_slices(ctx, ["http"])
        assert ctx.frontier.domain_status("other.example") == "pending"
        assert ctx.frontier.domain_status("second.example") == "pending"
        assert ctx.frontier.domain_status("google.com") is None
        assert ctx.frontier.domain_status("unrelated.example") is None
        edges = _edges(tmp_path)
        assert ("127.0.0.1", "links_to", "other.example", f"http://{dom}/") in edges, (
            edges
        )
        events = _events(tmp_path)
        assert any(
            e["domain"] == "other.example"
            and e["page_url"] == f"http://{dom}/"
            and e["source_domain"] == "127.0.0.1"
            for e in events
        ), events
        assert ctx.metrics["link_seeds_this_cycle"] == 2
        ctx.close()
    finally:
        srv.shutdown()


def test_link_seeding_off_registers_nothing(tmp_path: Path) -> None:
    srv, dom = _serve(f"<html><body>{HOME_LINKS}</body></html>")
    try:
        ctx = build_context(tmp_path, {dom}, _cfg(tmp_path, link_seeding=False))
        run_slices(ctx, ["http"])
        assert ctx.frontier.domain_status("other.example") is None
        assert _edges(tmp_path) == []
        ctx.close()
    finally:
        srv.shutdown()


def test_registrable_domain_rules() -> None:
    assert registrable_domain("www.sub.other.example") == "other.example"
    assert registrable_domain("shop.example.co.uk") == "example.co.uk"
    assert registrable_domain("127.0.0.1:8080") == "127.0.0.1"
    assert registrable_domain("localhost:6799") == "localhost"


def test_per_page_and_per_cycle_caps_and_dedupe(tmp_path: Path) -> None:
    links = [f"https://d{i}.example/about" for i in range(6)]
    ctx = build_context(
        tmp_path,
        {"source.example"},
        _cfg(tmp_path, link_seed_max_per_page=2, link_seed_max_per_cycle=3),
    )
    seeded = seed_from_links(
        ctx,
        links,
        "source.example",
        "source.example",
        "https://source.example/",
        PRIORITY,
    )
    assert seeded == 2
    assert ctx.metrics["link_seeds_this_cycle"] == 2
    # Second sighting of a seeded domain does not re-register or re-edge.
    again = seed_from_links(
        ctx,
        ["https://d0.example/team"],
        "source.example",
        "source.example",
        "https://source.example/two",
        PRIORITY,
    )
    assert again == 0
    # Per-cycle cap: one more new domain, then the budget is exhausted.
    more = seed_from_links(
        ctx,
        ["https://fresh.example/about"],
        "source.example",
        "source.example",
        "https://source.example/three",
        PRIORITY,
    )
    assert more == 1
    blocked = seed_from_links(
        ctx,
        ["https://late.example/about"],
        "source.example",
        "source.example",
        "https://source.example/four",
        PRIORITY,
    )
    assert blocked == 0
    assert ctx.frontier.domain_status("late.example") is None
    assert ctx.frontier.domain_status("d0.example") == "pending"
    assert ctx.metrics["link_seeds_this_cycle"] == 3
    ctx.close()
