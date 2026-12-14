"""Guard proxy: probes, fail-closed fleet map, slice queue preservation."""

import socket
import threading
import time
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.daemon.browser_fleet import BrowserFleet
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import SliceResult
from walkcroc.kernel.proxyguard import healthy_aliases, probe_endpoint
from walkcroc.slices.browser_walk import _drain


def _listener() -> tuple[socket.socket, int]:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(4)
    return sock, int(sock.getsockname()[1])


def test_probe_live_and_dead_endpoints() -> None:
    sock, port = _listener()
    try:
        assert probe_endpoint(f"http://127.0.0.1:{port}")
        assert not probe_endpoint("http://127.0.0.1:1")
        aliases = healthy_aliases(
            [
                {"alias": "live", "url": f"http://user:secret@127.0.0.1:{port}"},
                {"alias": "dead", "url": "http://127.0.0.1:1"},
            ]
        )
        assert aliases == ["live"]
    finally:
        sock.close()


def test_fleet_map_refuses_without_healthy_proxy(tmp_path: Path) -> None:
    def fake(task: tuple[str, int, int, str | None]) -> list[dict[str, object]]:
        return [{"domain": task[0], "emails": []}]

    fleet = BrowserFleet(1, worker_fn=fake)
    fleet.set_proxies([{"alias": "dead", "url": "http://127.0.0.1:1"}])
    fleet.start()
    try:
        started = time.time()
        mapped = fleet.map_tasks(
            [("example.dev", 1, 10, "https://example.dev/")], threading.Event()
        )
        assert mapped is None
        assert time.time() - started < 10
        stats = fleet.proxy_stats()
        assert stats["configured"] == 1
        assert stats["healthy"] == []
    finally:
        fleet.shutdown(timeout=5)


def test_slice_drain_guard_preserves_queue(tmp_path: Path) -> None:
    cfg = CrawlConfig(
        out_dir=tmp_path,
        browser_lane=True,
        proxy_endpoints=[{"alias": "dead", "url": "http://127.0.0.1:1"}],
    )
    ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
    entry = {
        "domain": "fixture.dev",
        "url": "https://fixture.dev/app",
        "reason": "js_empty_or_thin",
    }
    ctx.frontier.append_browser_queue(entry)
    before = (tmp_path / "browser_queue.jsonl").read_text()
    result = SliceResult()
    _drain(ctx, result)
    assert result.pages == 0
    assert (tmp_path / "browser_queue.jsonl").read_text() == before
    ctx.close()
