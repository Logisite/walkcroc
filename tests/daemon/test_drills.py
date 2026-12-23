"""Failure drills: foreign port, torn config, orphans, quarantine, kill -9."""

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from walkcroc.bootstrap import build_context
from walkcroc.cli.client import Client
from walkcroc.daemon import api, lifecycle, supervisor
from walkcroc.daemon.serve import serve
from walkcroc.kernel.config import CrawlConfig
from walkcroc.slices.http_walk.quanta import quanta as http_quanta


def _wait_for(predicate: Callable[[], bool], timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return predicate()


def test_foreign_port_refused_structured(tmp_path: Path) -> None:
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))
    port = int(holder.getsockname()[1])
    state = tmp_path / "state"
    try:
        assert serve(out_dir=tmp_path / "out", state_dir=state, port=port) == 2
    finally:
        holder.close()
    events = [
        json.loads(line)
        for line in (state / "logs" / "walkcroc.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert events[-1]["reason"] == "port_in_use"


def test_half_written_config_keeps_last_good(tmp_path: Path) -> None:
    state = tmp_path / "state"
    state.mkdir(parents=True)
    config_path = state / "config.toml"
    config_path.write_text("[browser]\nbrowser_workers = 2\n", encoding="utf-8")
    cfg = CrawlConfig(out_dir=tmp_path, browser_workers=2)
    stop = threading.Event()
    log_path = state / "logs" / "walkcroc.jsonl"
    watcher = supervisor.ConfigWatcher(config_path, cfg, log_path, stop, interval=0.1)
    watcher.start()
    try:
        config_path.write_text("[browser]\nbrowser_workers = ", encoding="utf-8")
        assert _wait_for(
            lambda: log_path.exists() and "config.reload_failed" in log_path.read_text()
        )
        assert cfg.browser_workers == 2
    finally:
        stop.set()
        watcher.join(timeout=10)


def test_orphan_process_group_reaped(tmp_path: Path) -> None:
    pid_file = tmp_path / "orphan.pid"
    maker = (
        "import subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(30)', 'camoufox-fake'], start_new_session=True)\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
    )
    subprocess.run([sys.executable, "-c", maker], check=True, timeout=30)
    assert _wait_for(pid_file.exists)
    orphan = int(pid_file.read_text().strip())
    stat = Path(f"/proc/{orphan}/stat").read_text().split()
    assert int(stat[3]) == 1, stat
    state = tmp_path / "state"
    lifecycle.write_service_info(state, {"pid": orphan, "host": "127.0.0.1", "port": 0})
    reaped = lifecycle.reap_orphans(state)
    assert orphan in reaped

    def _gone() -> bool:
        stat_path = Path(f"/proc/{orphan}/stat")
        if not stat_path.exists():
            return True
        with suppress(Exception):
            return stat_path.read_text().split()[2] == "Z"
        return False

    assert _wait_for(_gone)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        body = b"<html><body>alice@fixture.dev</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


def test_quarantined_domain_skipped_by_quanta(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    good = f"127.0.0.1:{srv.server_address[1]}"
    try:
        failures = "".join(
            json.dumps(
                {
                    "lane": "http",
                    "domain": "bad.dev",
                    "url": "https://bad.dev/",
                    "error": "x",
                    "ts": time.time(),
                }
            )
            + "\n"
            for _i in range(3)
        )
        (tmp_path / "failures.jsonl").write_text(failures, encoding="utf-8")
        cfg = CrawlConfig(
            out_dir=tmp_path, http_lane=True, browser_lane=False, delay_seconds=0
        )
        ctx = build_context(tmp_path, {good, "bad.dev"}, cfg)
        pieces = list(http_quanta(ctx))
        assert len(pieces) == 1, pieces
        ctx.close()
    finally:
        srv.shutdown()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _health_ok(port: int) -> bool:
    try:
        return (
            httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=2).status_code
            == 200
        )
    except Exception:
        return False


def test_kill9_daemon_restart_steals_lock_and_serves(tmp_path: Path) -> None:
    out = tmp_path / "out"
    state = tmp_path / "state"
    state.mkdir(parents=True)
    (state / "config.toml").write_text(
        "[crawl]\ndomain_time_budget = 2\ndelay_seconds = 0\n"
        "[toggles]\nbrowser_lane = false\n",
        encoding="utf-8",
    )
    port = _free_port()
    src = str(Path(__file__).resolve().parents[2] / "src")
    env = {**os.environ, "PYTHONPATH": src}
    cmd = [
        sys.executable,
        "-m",
        "walkcroc.cli",
        "--state-dir",
        str(state),
        "serve",
        "--out-dir",
        str(out),
        "--port",
        str(port),
        "--cycle-sleep",
        "0.2",
    ]
    with (
        (tmp_path / "first.log").open("w") as first_log,
        (tmp_path / "second.log").open("w") as second_log,
    ):
        first = subprocess.Popen(
            cmd, env=env, stdout=first_log, stderr=subprocess.STDOUT
        )
        try:
            assert _wait_for(lambda: _health_ok(port), timeout=60), (
                "first daemon never healthy: "
                f"{(tmp_path / 'first.log').read_text()[-800:]}"
            )
            os.kill(first.pid, signal.SIGKILL)
            first.wait(timeout=10)
            second = subprocess.Popen(
                cmd, env=env, stdout=second_log, stderr=subprocess.STDOUT
            )
            try:
                assert _wait_for(lambda: _health_ok(port), timeout=60), (
                    "restarted daemon not healthy: "
                    f"{(tmp_path / 'second.log').read_text()[-800:]}"
                )
                client = Client(state)
                assert client.running()
                assert client.stats()["frontier"] is not None
                assert client.stop()["stopping"] is True
                assert second.wait(timeout=120) == 0
            finally:
                if second.poll() is None:
                    second.kill()
                    second.wait(timeout=10)
        finally:
            if first.poll() is None:
                first.kill()
                first.wait(timeout=10)


def test_quarantine_expires_after_long_interval(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    good = f"127.0.0.1:{srv.server_address[1]}"
    try:
        old = time.time() - 7200
        failures = "".join(
            json.dumps(
                {
                    "lane": "http",
                    "domain": "bad.dev",
                    "url": "https://bad.dev/",
                    "error": "x",
                    "ts": old,
                }
            )
            + "\n"
            for _i in range(3)
        )
        (tmp_path / "failures.jsonl").write_text(failures, encoding="utf-8")
        cfg = CrawlConfig(
            out_dir=tmp_path, http_lane=True, browser_lane=False, delay_seconds=0
        )
        ctx = build_context(tmp_path, {good, "bad.dev"}, cfg)
        pieces = list(http_quanta(ctx))
        assert len(pieces) >= 2, pieces
        ctx.close()
    finally:
        srv.shutdown()


def test_deleted_token_fails_closed(tmp_path: Path) -> None:
    out = tmp_path / "out"
    state = tmp_path / "state"
    out.mkdir(parents=True)
    token = lifecycle.issue_token(state)
    stop = threading.Event()
    httpd = api.create_server(out, state, "127.0.0.1", 0, token, stop)
    port = int(httpd.server_address[1])
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        headers = {"Authorization": f"Bearer {token}"}
        ok = httpx.get(f"http://127.0.0.1:{port}/api/stats", headers=headers, timeout=5)
        assert ok.status_code == 200
        (state / "daemon.token").unlink()
        denied = httpx.get(
            f"http://127.0.0.1:{port}/api/stats", headers=headers, timeout=5
        )
        assert denied.status_code == 401
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=10)


def test_disk_guard_threshold(tmp_path: Path) -> None:
    assert lifecycle.disk_ok(tmp_path, 0)
    assert not lifecycle.disk_ok(tmp_path, 10**18)
