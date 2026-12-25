"""Supervisor: process-group termination, config reload, stop escalation."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from walkcroc.bootstrap import build_context
from walkcroc.cli import main
from walkcroc.daemon import lifecycle, supervisor
from walkcroc.kernel.config import CrawlConfig
from walkcroc.slices.browser_walk import _account_recs
from walkcroc.slices.browser_walk.pool import pool_deep
from walkcroc.slices.registry import run_slices


def _wait_for(predicate: Callable[[], bool], timeout: float = 15.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return predicate()


def _pid_dead(pid: int) -> bool:
    stat_path = Path(f"/proc/{pid}/stat")
    if not stat_path.exists():
        return True
    parts = stat_path.read_text().split()
    return len(parts) > 2 and parts[2] == "Z"


def test_terminate_all_kills_grandchildren(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    lines = [
        "import subprocess, sys, time",
        "child = subprocess.Popen(",
        "    [sys.executable, '-c', 'import time; time.sleep(30)'])",
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))",
        "time.sleep(30)",
    ]
    code = "\n".join(lines) + "\n"
    proc = subprocess.Popen(
        [sys.executable, "-c", code], start_new_session=True, text=True
    )
    try:
        assert _wait_for(
            lambda: pid_file.exists() and pid_file.read_text().strip().isdigit()
        ), "grandchild pid never written"
        grandchild = int(pid_file.read_text().strip())
        sup = supervisor.Supervisor(threading.Event())
        sup.register(proc)
        report = sup.terminate_all(timeout=10.0)
        assert report["survivors"] == [], report
        assert proc.poll() is not None
        assert _pid_dead(grandchild)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


def test_config_watcher_applies_keeps_last_good_and_reports_restart(
    tmp_path: Path,
) -> None:
    state = tmp_path / "state"
    config_path = state / "config.toml"
    state.mkdir(parents=True)
    config_path.write_text(
        "[browser]\nbrowser_workers = 2\n[crawl]\ndelay_seconds = 0.5\n",
        encoding="utf-8",
    )
    cfg = CrawlConfig(out_dir=tmp_path, browser_workers=2, delay_seconds=0.5)
    stop = threading.Event()
    log_path = state / "logs" / "walkcroc.jsonl"
    watcher = supervisor.ConfigWatcher(config_path, cfg, log_path, stop, interval=0.1)
    watcher.start()
    try:
        config_path.write_text(
            "[browser]\nbrowser_workers = 3\n[crawl]\ndelay_seconds = 1.5\n"
            "[daemon]\nport = 9999\n",
            encoding="utf-8",
        )
        assert _wait_for(lambda: cfg.browser_workers == 3), cfg.browser_workers
        assert cfg.delay_seconds == 1.5
        assert _wait_for(
            lambda: log_path.exists() and "config.reloaded" in log_path.read_text()
        )
        events = [json.loads(line) for line in log_path.read_text().splitlines()]
        reloaded = [e for e in events if e["event"] == "config.reloaded"]
        assert reloaded[-1]["changed"]["browser.browser_workers"] == [2, 3]
        assert reloaded[-1]["restart_required"] == ["daemon.port"]
        config_path.write_text(
            '[browser]\nbrowser_workers = "many"\n', encoding="utf-8"
        )
        assert _wait_for(lambda: "config.reload_failed" in log_path.read_text())
        assert cfg.browser_workers == 3
    finally:
        stop.set()
        watcher.join(timeout=10)


def test_browser_respawn_retried_once_and_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import walkcroc.slices.browser_walk.pool as pool_mod

    calls = {"deep": 0, "reset": 0}

    def fake_deep(*args: object, **kwargs: object) -> list[dict[str, object]]:
        calls["deep"] += 1
        if calls["deep"] == 1:
            return [
                {
                    "domain": "example.dev",
                    "url": "https://example.dev/",
                    "error": "browser has been closed",
                }
            ]
        return [{"domain": "example.dev", "url": "https://example.dev/", "emails": []}]

    def fake_reset() -> None:
        calls["reset"] += 1

    monkeypatch.setattr(pool_mod, "deep_walk", fake_deep)
    monkeypatch.setattr(pool_mod, "reset_browser", fake_reset)
    recs = pool_deep(("example.dev", 1, 10, None))
    assert calls == {"deep": 2, "reset": 1}
    assert recs[0].get("respawned") is True
    ctx = build_context(tmp_path, {"example.dev"}, CrawlConfig(out_dir=tmp_path))
    from walkcroc.kernel.context import SliceResult

    result = SliceResult()
    with (tmp_path / "browser_results.jsonl").open("a", encoding="utf-8") as fh:
        copied = [dict(r) for r in recs]
        _account_recs(ctx, result, copied, "browser", fh)
    events = (tmp_path / "events.jsonl").read_text()
    assert "browser.respawned" in events
    ctx.close()


def test_cli_stop_fallback_escalates_to_sigkill(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sh_path = shutil.which("sh")
    assert sh_path is not None
    proc = subprocess.Popen(
        [sh_path, "-c", "trap '' TERM; sleep 30"],
        start_new_session=True,
        text=True,
    )
    state = tmp_path / "state"
    try:
        lifecycle.issue_token(state)
        lifecycle.write_service_info(
            state, {"pid": proc.pid, "host": "127.0.0.1", "port": 1}
        )
        assert main(["--state-dir", str(state), "stop"]) == 0
        assert "SIGKILL" in capsys.readouterr().out
        assert _wait_for(lambda: proc.poll() is not None, timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)


class _SlowHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        time.sleep(3)
        body = b"<html><body>slow@fixture.dev</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        pass


def _descendant_camoufox() -> list[int]:
    parents: dict[int, int] = {}
    cmds: dict[int, str] = {}
    for stat_file in Path("/proc").glob("[0-9]*/stat"):
        with suppress(Exception):
            parts = stat_file.read_text().split()
            pid, ppid = int(parts[0]), int(parts[3])
            cmd = (stat_file.parent / "cmdline").read_bytes().decode(errors="ignore")
            parents[pid] = ppid
            cmds[pid] = cmd
    found: list[int] = []
    for pid, cmd in cmds.items():
        if not any(name in cmd for name in ("camoucat", "camoufox")):
            continue
        cursor = pid
        while cursor > 1:
            if cursor == os.getpid():
                found.append(pid)
                break
            cursor = parents.get(cursor, 1)
    return found


def _browser_ready() -> bool:
    from walkcroc.slices.browser_walk import browser_ready

    return browser_ready()


@pytest.mark.skipif(
    not _browser_ready(),
    reason="browser binary not installed locally; VM leg runs it",
)
def test_browser_pool_stop_leaves_no_children(tmp_path: Path) -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _SlowHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    dom = f"127.0.0.1:{port}"
    try:
        cfg = CrawlConfig(
            out_dir=tmp_path, http_lane=False, browser_lane=True, browser_workers=2
        )
        ctx = build_context(tmp_path, {"fixture.dev"}, cfg)
        for i in range(4):
            ctx.frontier.append_browser_queue(
                {
                    "domain": dom,
                    "url": f"http://{dom}/slow{i}",
                    "reason": "js_empty_or_thin",
                }
            )
        worker = threading.Thread(target=lambda: run_slices(ctx, ["browser"]))
        worker.start()
        time.sleep(3)
        ctx.stop.set()
        worker.join(timeout=20)
        assert not worker.is_alive()
        ctx.close()
        assert _descendant_camoufox() == []
    finally:
        srv.shutdown()


def test_clone_section_schema_and_apply(tmp_path: Path) -> None:
    from walkcroc.daemon.config_file import apply_to_config, load_config_file

    path = tmp_path / "config.toml"
    path.write_text(
        '[clone]\norgs = ["Skyvern-AI", "Eventual-Inc"]\n'
        'github_mode = "clone"\nmax_repos = 12\nkeep_clones = true\n'
        "[crawl]\ngraph_expand_depth = 2\nrespect_robots = false\n"
        "with_commoncrawl = true\nlink_seeding = false\n"
        "link_seed_max_per_page = 4\nlink_seed_max_per_cycle = 25\n"
        'link_seed_denylist = ["spam.example"]\n',
        encoding="utf-8",
    )
    classified = load_config_file(path)
    assert classified.errors == []
    cfg = CrawlConfig(out_dir=tmp_path)
    changed = apply_to_config(cfg, classified.applicable)
    assert cfg.clone_orgs == ["Skyvern-AI", "Eventual-Inc"]
    assert cfg.github_mode == "clone"
    assert cfg.graph_expand_depth == 2
    assert cfg.respect_robots is False
    assert cfg.keep_clones is True
    assert cfg.with_commoncrawl is True
    assert cfg.link_seeding is False
    assert cfg.link_seed_max_per_page == 4
    assert cfg.link_seed_max_per_cycle == 25
    assert cfg.link_seed_denylist == ["spam.example"]
    assert changed["clone.orgs"] == [[], ["Skyvern-AI", "Eventual-Inc"]]
    bad = tmp_path / "bad.toml"
    bad.write_text('[clone]\norgs = "Skyvern-AI"\n', encoding="utf-8")
    assert load_config_file(bad).errors
