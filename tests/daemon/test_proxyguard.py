"""Guard proxy: probes, fail-closed fleet map, slice queue preservation."""

import socket
import threading
import time
from pathlib import Path

from walkcroc.bootstrap import build_context
from walkcroc.daemon.browser_fleet import BrowserFleet
from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.context import SliceResult
from walkcroc.kernel.fetch.proxyguard import healthy_aliases, probe_endpoint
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


def test_browser_kwargs_profile_and_proxy() -> None:
    from walkcroc.slices.browser_walk.pool import _browser_kwargs

    plain = _browser_kwargs()
    assert "proxy" not in plain
    assert "viewport" not in plain
    full = _browser_kwargs(
        "http://127.0.0.1:8080",
        {"viewport_w": 1280, "viewport_h": 720, "locale": "de-DE"},
    )
    assert full["proxy"] == {"server": "http://127.0.0.1:8080"}
    assert full["viewport"] == {"width": 1280, "height": 720}
    assert full["locale"] == "de-DE"


def test_capture_on_visit_failure(tmp_path: Path) -> None:
    from walkcroc.slices.browser_walk.visit import visit_page

    class FakePage:
        url = "https://example.dev/app"

        def set_default_timeout(self, ms: float) -> None:
            del ms

        def goto(self, url: str, wait_until: str = "", timeout: float = 0) -> None:
            del url, wait_until, timeout
            msg = "Timeout 30000ms exceeded"
            raise RuntimeError(msg)

        def screenshot(self, path: str) -> None:
            Path(path).write_bytes(b"png-bytes")

        def content(self) -> str:
            return "<html>captured</html>"

        def close(self) -> None:
            pass

    class FakeCtx:
        def new_page(self) -> FakePage:
            return FakePage()

    rec: dict[str, object] = {"errors": []}
    capture_dir = tmp_path / "captures"
    links = visit_page(
        FakeCtx(), "https://example.dev/app", rec, capture_dir=capture_dir
    )  # type: ignore[arg-type]  # duck-typed ctx for the capture test
    assert links == []
    files = sorted(p.name for p in capture_dir.iterdir())
    assert len(files) == 2
    assert files[0].endswith(".html")


def test_profiles_config_roundtrip(tmp_path: Path) -> None:
    from walkcroc.daemon.config_file import apply_to_config, load_config_file

    path = tmp_path / "config.toml"
    path.write_text(
        "[[profiles]]\nname = 'a'\nseed = 7\nviewport_w = 1280\n"
        "viewport_h = 720\nlocale = 'de-DE'\nproxy_alias = 'eu'\n",
        encoding="utf-8",
    )
    classified = load_config_file(path)
    assert classified.errors == []
    cfg = CrawlConfig(out_dir=tmp_path)
    changed = apply_to_config(cfg, classified.applicable)
    assert cfg.browser_profiles[0]["seed"] == 7
    assert "profiles.profiles" in changed
