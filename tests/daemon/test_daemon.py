"""Daemon: loopback API gating, instance lock, structured startup failure."""

import json
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from walkcroc.cli import main
from walkcroc.cli.client import Client, ClientError
from walkcroc.daemon import api, lifecycle
from walkcroc.daemon.serve import serve


def _start(
    tmp_path: Path,
) -> tuple[
    ThreadingHTTPServer, Path, Path, int, str, threading.Event, threading.Thread
]:
    out = tmp_path / "out"
    state = tmp_path / "state"
    out.mkdir(parents=True, exist_ok=True)
    token = lifecycle.issue_token(state)
    stop = threading.Event()
    httpd = api.create_server(out, state, "127.0.0.1", 0, token, stop)
    port = int(httpd.server_address[1])
    lifecycle.write_service_info(
        state,
        {"pid": os.getpid(), "host": "127.0.0.1", "port": port, "out_dir": str(out)},
    )
    thread = threading.Thread(
        target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    return httpd, out, state, port, token, stop, thread


def _stop_all(httpd: ThreadingHTTPServer, thread: threading.Thread) -> None:
    httpd.shutdown()
    httpd.server_close()
    thread.join(timeout=10)


def test_health_public_and_everything_else_token_gated(tmp_path: Path) -> None:
    httpd, _out, _state, port, token, _stop, thread = _start(tmp_path)
    try:
        base = f"http://127.0.0.1:{port}"
        health = httpx.get(f"{base}/api/health", timeout=5)
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.json()["service"] == "walkcroc"
        assert health.json()["phase"] == "running"
        assert httpx.get(f"{base}/api/stats", timeout=5).status_code == 401
        bad = httpx.get(
            f"{base}/api/stats",
            headers={"Authorization": "Bearer wrong-token"},
            timeout=5,
        )
        assert bad.status_code == 401
        good = httpx.get(
            f"{base}/api/stats",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5,
        )
        assert good.status_code == 200
        assert httpx.get(f"{base}/api/ready", timeout=5).status_code == 401
        ready = httpx.get(
            f"{base}/api/ready",
            headers={"Authorization": f"Bearer {token}"},
            timeout=5,
        )
        assert ready.status_code == 200
        assert ready.json()["ready"] is True
        assert ready.json()["checks"]["db"] is True
        body = good.json()
        assert isinstance(body["frontier"], dict)
        assert isinstance(body["graph"], dict)
        evil = httpx.get(
            f"{base}/api/stats",
            headers={"Authorization": f"Bearer {token}", "Host": "evil.example:9999"},
            timeout=5,
        )
        assert evil.status_code == 403
    finally:
        _stop_all(httpd, thread)


def test_client_and_cli_render_from_api(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    httpd, _out, state, _port, _token, stop, thread = _start(tmp_path)
    try:
        client = Client(state)
        assert client.running()
        assert "frontier" in client.stats()
        assert client.emails("fixture.dev")["emails"] == []
        assert client.tree("fixture.dev")["queued"] == []
        snap = client.watch()
        assert set(snap) >= {
            "frontier",
            "graph",
            "browser_queue_len",
            "recent_failures",
        }
        assert main(["--state-dir", str(state), "stats"]) == 0
        assert main(["--state-dir", str(state), "emails", "fixture.dev"]) == 0
        assert main(["--state-dir", str(state), "tree", "fixture.dev"]) == 0
        assert main(["--state-dir", str(state), "watch", "--once"]) == 0
        printed = capsys.readouterr().out
        assert "frontier" in printed
        assert main(["--state-dir", str(state), "stop"]) == 0
        assert stop.is_set()
        again = client.post("/api/stop")
        assert again["stopping"] is True
        assert again["phase"] == "draining"
    finally:
        _stop_all(httpd, thread)


def test_client_without_daemon_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = Client(tmp_path / "empty-state")
    assert not client.running()
    with pytest.raises(ClientError, match="daemon not running"):
        client.stats()
    assert main(["--state-dir", str(tmp_path / "empty-state"), "stats"]) == 1
    assert "daemon not running" in capsys.readouterr().err


def test_second_instance_lock_refused_with_pid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state = tmp_path / "state"
    with lifecycle.InstanceLock(state):
        try:
            with lifecycle.InstanceLock(state):
                pass
        except lifecycle.AlreadyRunning as e:
            caught = e
        else:
            raise AssertionError
        assert caught.pid == os.getpid()
        rc = serve(out_dir=tmp_path / "out", state_dir=state)
        assert rc == 3
    assert f"pid {os.getpid()}" in capsys.readouterr().err
    events = [
        json.loads(line)
        for line in (state / "logs" / "walkcroc.jsonl").read_text().splitlines()
    ]
    failed = [e for e in events if e["event"] == "daemon.start_failed"]
    assert failed
    assert failed[-1]["reason"] == "instance_locked"
    assert str(os.getpid()) in failed[-1]["detail"]


def test_startup_failure_is_one_structured_event(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad_out = tmp_path / "a-file"
    bad_out.write_text("not a directory", encoding="utf-8")
    state = tmp_path / "state"
    rc = serve(out_dir=bad_out, state_dir=state)
    assert rc == 2
    captured = capsys.readouterr()
    assert "Traceback" not in captured.out + captured.err
    events = [
        json.loads(line)
        for line in (state / "logs" / "walkcroc.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert len(events) == 1
    assert events[0]["event"] == "daemon.start_failed"
    assert events[0]["reason"]
    assert events[0]["detail"]


def test_stale_registry_pid_reuse_rejected(tmp_path: Path) -> None:
    state = tmp_path / "state"
    lifecycle.issue_token(state)
    lifecycle.write_service_info(
        state,
        {
            "pid": os.getpid(),
            "host": "127.0.0.1",
            "port": 6799,
            "proc_start": "1",
        },
    )
    assert not Client(state).running()
