"""Daemon scrape endpoint: static page, lazy JS page, SSRF refusal."""

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from walkcroc.cli import main
from walkcroc.daemon import api, lifecycle
from walkcroc.daemon.api import DaemonHTTPServer
from walkcroc.kernel.config import CrawlConfig


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        pages = {
            "/": (
                "<html><head><title>Fixture</title></head><body>"
                "<p>hello static world alice@fixture.dev</p>"
                '<a href="/about">about</a></body></html>'
            ),
            "/lazy": (
                "<html><body><div style='height:3000px'>top</div>"
                "<script src='/lazy.js'></script></body></html>"
            ),
            "/lazy.js": (
                "setTimeout(() => {"
                "const e = ['la' + 'te', '@fixture' + '.dev'].join('');"
                "document.body.insertAdjacentHTML('beforeend','<p>' + e + '</p>');"
                "}, 900);"
                "addEventListener('scroll', () => {"
                "if (scrollY > 1000) document.body.insertAdjacentHTML("
                "'beforeend','<p>' + ['de' + 'ep', '@fixture' + '.dev'].join('')"
                " + '</p>');"
                "});"
            ),
        }
        body = pages.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "text/javascript" if self.path.endswith(".js") else "text/html",
        )
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args: object) -> None:
        pass


def _fixture() -> tuple[ThreadingHTTPServer, threading.Thread, int]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    return srv, thread, int(srv.server_address[1])


def _start(
    tmp_path: Path, allow_private: bool
) -> tuple[DaemonHTTPServer, int, str, Path, threading.Thread]:
    out = tmp_path / "out"
    state = tmp_path / "state"
    out.mkdir(parents=True, exist_ok=True)
    token = lifecycle.issue_token(state)
    cfg = CrawlConfig(
        out_dir=out, scrape_allow_private=allow_private, scrape_timeout_seconds=90
    )
    httpd = api.create_server(
        out, state, "127.0.0.1", 0, token, threading.Event(), config=cfg
    )
    port = int(httpd.server_address[1])
    lifecycle.write_service_info(
        state,
        {"pid": os.getpid(), "host": "127.0.0.1", "port": port, "out_dir": str(out)},
    )
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return httpd, port, token, state, thread


def _stop(httpd: DaemonHTTPServer, thread: threading.Thread) -> None:
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=10)


def _post(port: int, token: str, url: str) -> httpx.Response:
    return httpx.post(
        f"http://127.0.0.1:{port}/api/scrape",
        json={"url": url},
        headers={"Authorization": f"Bearer {token}"},
        timeout=120,
    )


def test_scrape_static_page_and_cli(tmp_path: Path) -> None:
    srv, _thread, fport = _fixture()
    httpd, port, token, state, thread = _start(tmp_path, allow_private=True)
    try:
        url = f"http://127.0.0.1:{fport}/"
        resp = _post(port, token, url)
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["status"] == 200
        assert payload["title"] == "Fixture"
        assert "hello static world" in payload["text"]
        assert "alice@fixture.dev" in payload["emails"]
        assert any("about" in link for link in payload["links"])
        assert (
            httpx.post(
                f"http://127.0.0.1:{port}/api/scrape", json={"url": url}, timeout=5
            ).status_code
            == 401
        )
        assert main(["--state-dir", str(state), "fetch", url]) == 0
        assert main(["--state-dir", str(state), "fetch", "--json", url]) == 0
    finally:
        _stop(httpd, thread)
        srv.shutdown()


def test_scrape_refuses_private_target_by_default(tmp_path: Path) -> None:
    srv, _thread, fport = _fixture()
    httpd, port, token, state, thread = _start(tmp_path, allow_private=False)
    try:
        resp = _post(port, token, f"http://127.0.0.1:{fport}/")
        assert resp.status_code == 403
        assert resp.json()["error"] == "blocked_target"
        meta = _post(port, token, "http://169.254.169.254/latest/meta-data/")
        assert meta.status_code == 403
        assert meta.json()["error"] == "blocked_target"
        events = [
            json.loads(line)
            for line in (state / "logs" / "walkcroc.jsonl").read_text().splitlines()
            if line.strip()
        ]
        assert any(e["event"] == "browser.scrape_failed" for e in events)
    finally:
        _stop(httpd, thread)
        srv.shutdown()


def _browser_ready() -> bool:
    from walkcroc.slices.browser_walk import browser_ready

    return browser_ready()


@pytest.mark.skipif(not _browser_ready(), reason="browser binary not installed locally")
def test_scrape_lazy_js_page(tmp_path: Path) -> None:
    srv, _thread, fport = _fixture()
    httpd, port, token, _state, thread = _start(tmp_path, allow_private=True)
    try:
        resp = _post(port, token, f"http://127.0.0.1:{fport}/lazy")
        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert "late@fixture.dev" in payload["emails"]
        assert "deep@fixture.dev" in payload["emails"]
        assert payload["rendered"] is True
    finally:
        _stop(httpd, thread)
        srv.shutdown()


def test_blocked_reason_allows_public_literals() -> None:
    from walkcroc.daemon.api.scrape import blocked_reason

    assert blocked_reason("http://93.184.216.34/", allow_private=False) is None
    assert blocked_reason("http://8.8.8.8/", allow_private=False) is None
    assert blocked_reason("http://[fec0::1]/", allow_private=False) == "blocked_target"
    assert (
        blocked_reason("http://192.168.1.1/", allow_private=False) == "blocked_target"
    )
