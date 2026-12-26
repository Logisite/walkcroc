"""Desired-state specs: loader, last-good, reconciler, init/apply/plan/status."""

import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from walkcroc.bootstrap import run_cycle
from walkcroc.cli import main
from walkcroc.cli.client import Client
from walkcroc.daemon import api, lifecycle
from walkcroc.daemon.specs import (
    SAMPLE_SPEC,
    SpecRegistry,
    parse_spec_text,
)
from walkcroc.kernel.config import CrawlConfig


def _spec_text(name: str, domain: str) -> str:
    return (
        "schema_version = 1\n\n[spec]\n"
        f'name = "{name}"\nkind = "exhaust"\npriority = 5\n'
        'completion = "exhausted"\n\n'
        f'[targets]\ndomains = ["{domain}"]\n\n'
        "[behaviours]\nhttp = true\n"
    )


def test_parse_sample_and_invalid_specs() -> None:
    spec, errors = parse_spec_text(SAMPLE_SPEC, source="example-hunt.toml")
    assert errors == []
    assert spec is not None
    assert spec.name == "example-hunt"
    bad_kind = SAMPLE_SPEC.replace('kind = "hunt"', 'kind = "explode"')
    _s, errs = parse_spec_text(bad_kind)
    assert errs
    assert any("kind" in e for e in errs)
    bad_cap = SAMPLE_SPEC.replace("max_depth = 3", "max_depth = 'deep'")
    _s2, errs2 = parse_spec_text(bad_cap)
    assert errs2
    assert any("max_depth" in e for e in errs2)
    bad_sel = SAMPLE_SPEC.replace(
        'selectors = ["pending"]', 'selectors = ["everything"]'
    )
    _s3, errs3 = parse_spec_text(bad_sel)
    assert errs3
    assert any("selector" in e for e in errs3)


def test_registry_keeps_last_good_on_invalid(tmp_path: Path) -> None:
    desired = tmp_path / "desired"
    desired.mkdir(parents=True)
    path = desired / "alpha.toml"
    path.write_text(_spec_text("alpha", "example.dev"), encoding="utf-8")
    log_path = tmp_path / "events.jsonl"
    registry = SpecRegistry(desired, log_path, threading.Event())
    registry.reload()
    time.sleep(1.1)
    registry.reload()
    names = [s.name for s in registry.snapshot()]
    assert names == ["alpha"]
    first_hash = registry.snapshot()[0].content_hash
    path.write_text('schema_version = 1\n[spec]\nkind = "explode"\n', encoding="utf-8")
    registry.reload()
    time.sleep(1.1)
    registry.reload()
    specs = registry.snapshot()
    assert [s.name for s in specs] == ["alpha"]
    assert specs[0].content_hash == first_hash
    assert "spec.reload_failed" in log_path.read_text()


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


def _server() -> tuple[ThreadingHTTPServer, str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"127.0.0.1:{srv.server_address[1]}"


def test_reconciler_runs_both_specs_and_satisfies(tmp_path: Path) -> None:
    srv1, dom1 = _server()
    srv2, dom2 = _server()
    try:
        s1, e1 = parse_spec_text(_spec_text("one", dom1))
        s2, e2 = parse_spec_text(_spec_text("two", dom2))
        assert e1 == []
        assert e2 == []
        assert s1 is not None
        assert s2 is not None
        cfg = CrawlConfig(
            out_dir=tmp_path, http_lane=True, browser_lane=False, delay_seconds=0
        )
        run_cycle(tmp_path, set(), cfg, specs=[s1, s2])
        state = json.loads((tmp_path / "state.json").read_text())
        assert state["metrics"]["spec:one"]["quanta_done"] >= 1
        assert state["metrics"]["spec:two"]["quanta_done"] >= 1
        run_cycle(tmp_path, set(), cfg, specs=[s1, s2])
        state = json.loads((tmp_path / "state.json").read_text())
        assert state["metrics"]["spec:one"]["status"] == "satisfied"
        assert state["metrics"]["spec:two"]["status"] == "satisfied"
    finally:
        srv1.shutdown()
        srv2.shutdown()


def test_init_apply_plan_status(tmp_path: Path) -> None:
    state = tmp_path / "state"
    assert main(["--state-dir", str(state), "init"]) == 0
    assert (state / "config.toml").exists()
    assert (state / "desired" / "example-hunt.toml").exists()
    marker = "# marker\n"
    (state / "config.toml").write_text(marker, encoding="utf-8")
    assert main(["--state-dir", str(state), "init"]) == 0
    assert (state / "config.toml").read_text() == marker
    my_spec = tmp_path / "myspec.toml"
    my_spec.write_text(_spec_text("mine", "example.dev"), encoding="utf-8")
    assert main(["--state-dir", str(state), "apply", str(my_spec)]) == 0
    assert (state / "desired" / "myspec.toml").exists()
    bad = tmp_path / "bad.toml"
    bad.write_text("schema_version = 9\n", encoding="utf-8")
    assert main(["--state-dir", str(state), "apply", str(bad)]) == 1
    # daemon plan/status against the applied spec
    registry = SpecRegistry(
        state / "desired", tmp_path / "events.jsonl", threading.Event()
    )
    registry.reload()
    time.sleep(1.1)
    registry.reload()
    names = {s.name for s in registry.snapshot()}
    assert "mine" in names
    out = tmp_path / "out"
    out.mkdir(parents=True, exist_ok=True)
    token = lifecycle.issue_token(state)
    httpd = api.create_server(
        out,
        state,
        "127.0.0.1",
        0,
        token,
        threading.Event(),
        mode="reconcile",
        specs_registry=registry,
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
    try:
        client = Client(state)
        planned = client.plan(my_spec.read_text(encoding="utf-8"))
        assert planned["valid"] is True
        assert planned["name"] == "mine"
        bad_plan = client.plan("schema_version = 9\n")
        assert bad_plan.get("valid") is not True
        status = client.status()
        assert status["mode"] == "reconcile"
        assert "mine" in {s["name"] for s in status["specs"]}
        assert main(["--state-dir", str(state), "status"]) == 0
        assert main(["--state-dir", str(state), "plan", str(my_spec)]) == 0
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=10)


def test_browser_quanta_precede_intel(tmp_path: Path) -> None:
    from walkcroc.bootstrap import build_context
    from walkcroc.bootstrap.specs import spec_quanta
    from walkcroc.daemon.specs import Spec

    cfg = CrawlConfig(out_dir=tmp_path, browser_lane=True, browser_max_batches=1)
    ctx = build_context(tmp_path, {"example.dev"}, cfg)
    try:
        ctx.frontier.append_browser_queue(
            {
                "domain": "example.dev",
                "url": "https://example.dev/",
                "reason": "js_empty_or_thin",
            }
        )
        spec = Spec(name="t", behaviours={"browser": True, "intel_dns": True})
        names = [name for name, _fn in spec_quanta(ctx, spec, ["example.dev"])]
        assert names
        from walkcroc.slices.browser_walk import browser_ready

        if browser_ready():
            assert names[0] == "browser"
        else:
            assert names[0] == "dns"
    finally:
        ctx.close()
