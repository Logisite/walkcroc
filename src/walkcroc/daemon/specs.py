"""Desired-state specs: TOML intent documents the reconciler converges to."""

from __future__ import annotations

import hashlib
import threading
import time
import tomllib
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from walkcroc.daemon import lifecycle

KINDS = frozenset({"hunt", "exhaust", "drain", "audit"})
SELECTORS = frozenset({"pending", "partial", "yielding", "browser_queue"})
BEHAVIOURS = frozenset(
    {
        "http",
        "browser",
        "clone",
        "intel_dns",
        "intel_registries",
        "intel_hn",
        "graphwalk",
    }
)
CAP_KINDS: dict[str, str] = {
    "max_pages_per_domain": "int",
    "max_depth": "int",
    "domain_time_budget": "int",
    "delay_seconds": "float",
    "max_domains_per_cycle": "int",
    "graph_expand_depth": "int",
    "browser_workers": "int",
    "browser_batch_pages": "int",
    "max_repos": "int",
    "github_mode": "str",
    "clone_orgs": "strlist",
    "max_domains_per_iteration": "int",
}
SECTIONS = frozenset({"spec", "targets", "behaviours", "caps"})


@dataclass
class Spec:
    name: str
    kind: str = "hunt"
    enabled: bool = True
    priority: int = 0
    completion: str = "continuous"
    domains: list[str] = field(default_factory=list)
    selectors: list[str] = field(default_factory=list)
    behaviours: dict[str, bool] = field(default_factory=dict)
    caps: dict[str, Any] = field(default_factory=dict)
    content_hash: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "enabled": self.enabled,
            "priority": self.priority,
            "completion": self.completion,
            "hash": self.content_hash,
            "source": self.source,
        }


def _kind_ok(value: object, kind: str) -> bool:
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "strlist":
        if not isinstance(value, list):
            return False
        return all(isinstance(v, str) for v in cast(list[object], value))
    return isinstance(value, str)


def _table(raw: dict[str, Any], key: str, errors: list[str]) -> dict[str, Any]:
    value = raw.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        errors.append(f"{key} section is not a table")
        return {}
    return cast(dict[str, Any], value)


def _validate_behaviours(tbl: dict[str, Any], errors: list[str]) -> dict[str, bool]:
    behaviours: dict[str, bool] = {}
    for key, value in tbl.items():
        if key not in BEHAVIOURS:
            errors.append(f"unknown behaviour: {key}")
        elif not isinstance(value, bool):
            errors.append(f"behaviour {key} must be bool")
        else:
            behaviours[key] = value
    return behaviours


def _validate_caps(tbl: dict[str, Any], errors: list[str]) -> dict[str, Any]:
    caps: dict[str, Any] = {}
    for key, value in tbl.items():
        kind = CAP_KINDS.get(key)
        if kind is None:
            errors.append(f"unknown cap: {key}")
        elif not _kind_ok(value, kind):
            errors.append(f"cap {key} must be {kind}")
        else:
            caps[key] = value
    return caps


def _spec_header(
    raw: dict[str, Any], source: str, errors: list[str]
) -> tuple[str, str, str, bool, int]:
    spec_tbl = _table(raw, "spec", errors)
    name = str(spec_tbl.get("name") or Path(source).stem or "unnamed")
    kind = str(spec_tbl.get("kind") or "hunt")
    if kind not in KINDS:
        errors.append(f"unknown kind: {kind}")
    completion = str(spec_tbl.get("completion") or "continuous")
    bad_completion = completion not in ("continuous", "exhausted")
    if bad_completion and not completion.startswith("until_emails:"):
        errors.append(f"unknown completion: {completion}")
    priority = spec_tbl.get("priority")
    return (
        name,
        kind,
        completion,
        bool(spec_tbl.get("enabled", True)),
        priority if isinstance(priority, int) else 0,
    )


def _spec_targets(
    raw: dict[str, Any], errors: list[str]
) -> tuple[list[str], list[str]]:
    targets = _table(raw, "targets", errors)
    domains_raw: object = targets.get("domains") or []
    selectors_raw: object = targets.get("selectors") or []
    if not _kind_ok(domains_raw, "strlist"):
        errors.append("targets.domains must be a list of strings")
        domains_raw = []
    if not _kind_ok(selectors_raw, "strlist"):
        errors.append("targets.selectors must be a list of strings")
        selectors_raw = []
    domains = cast(list[str], domains_raw)
    selectors = cast(list[str], selectors_raw)
    errors.extend(
        f"unknown selector: {sel}" for sel in selectors if sel not in SELECTORS
    )
    return domains, selectors


def _build_spec(raw: dict[str, Any], text: str, source: str, errors: list[str]) -> Spec:
    errors.extend(
        f"unknown section: {section}"
        for section in raw
        if section not in SECTIONS and section != "schema_version"
    )
    if raw.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    name, kind, completion, enabled, priority = _spec_header(raw, source, errors)
    domains, selectors = _spec_targets(raw, errors)
    behaviours = _validate_behaviours(_table(raw, "behaviours", errors), errors)
    caps = _validate_caps(_table(raw, "caps", errors), errors)
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    return Spec(
        name=name,
        kind=kind,
        enabled=enabled,
        priority=priority,
        completion=completion,
        domains=domains,
        selectors=selectors,
        behaviours=behaviours,
        caps=caps,
        content_hash=digest,
        source=source,
    )


def parse_spec_text(text: str, source: str = "") -> tuple[Spec | None, list[str]]:
    errors: list[str] = []
    try:
        raw = tomllib.loads(text)
    except Exception as e:
        return None, [f"unreadable spec: {type(e).__name__}: {e}"]
    spec = _build_spec(raw, text, source, errors)
    if errors:
        return None, errors
    return spec, []


def desired_mode(config_path: Path, desired_dir: Path, override: str = "auto") -> str:
    if override in ("cycle", "reconcile"):
        return override
    mode = ""
    if config_path.exists():
        with suppress(Exception):
            raw = tomllib.loads(config_path.read_text(encoding="utf-8"))
            daemon_obj = raw.get("daemon")
            if isinstance(daemon_obj, dict):
                daemon_tbl = cast(dict[str, Any], daemon_obj)
                mode = str(daemon_tbl.get("mode") or "")
    if mode in ("cycle", "reconcile"):
        return mode
    if desired_dir.exists() and any(desired_dir.glob("*.toml")):
        return "reconcile"
    return "cycle"


class SpecRegistry:
    """Last-good spec set from the desired directory, refreshed by polling."""

    def __init__(
        self, desired_dir: Path, event_log: Path, stop: threading.Event
    ) -> None:
        self.dir = Path(desired_dir)
        self.event_log = Path(event_log)
        self.stop = stop
        self._specs: dict[str, Spec] = {}
        self._mtimes: dict[Path, float] = {}
        self._pending: dict[Path, tuple[float, float]] = {}
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def snapshot(self) -> list[Spec]:
        with self._lock:
            return sorted(self._specs.values(), key=lambda s: (-s.priority, s.name))

    def start(self) -> None:
        self.reload()
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def join(self, timeout: float = 5.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None

    def reload(self) -> None:
        if not self.dir.exists():
            return
        for path in sorted(self.dir.glob("*.toml")):
            mtime = path.stat().st_mtime
            if self._mtimes.get(path) == mtime:
                continue
            self._load_one(path, mtime)

    def _load_one(self, path: Path, mtime: float) -> None:
        now = time.time()
        pending = self._pending.get(path)
        if pending is None or pending[0] != mtime:
            self._pending[path] = (mtime, now)
            return
        if now - pending[1] < 1.0:
            return
        self._mtimes[path] = mtime
        spec, errors = parse_spec_text(
            path.read_text(encoding="utf-8", errors="ignore"), source=str(path)
        )
        with self._lock:
            if spec is None:
                lifecycle.append_event(
                    self.event_log,
                    "spec.reload_failed",
                    {"file": path.name, "detail": "; ".join(errors)[:500]},
                )
                return
            self._specs[spec.name] = spec

    def _loop(self) -> None:
        while not self.stop.wait(0.5):
            with suppress(Exception):
                self.reload()


SAMPLE_SPEC = """schema_version = 1

[spec]
name = "example-hunt"
kind = "hunt"
enabled = true
priority = 10
completion = "continuous"

[targets]
domains = ["example.dev"]
selectors = ["pending"]

[behaviours]
http = true
browser = true
clone = false
intel_dns = true
intel_registries = false
intel_hn = false
graphwalk = false

[caps]
max_pages_per_domain = 25
max_depth = 3
browser_workers = 4
"""


DEFAULT_CONFIG = """# WalkCroc daemon config (generated by walkcroc init).
# Machine-local settings only; behaviour belongs in desired/*.toml specs.

[daemon]
host = "127.0.0.1"
port = 6799
mode = "auto"

[toggles]
http_lane = true
browser_lane = true
clone_lane = false
deepen_pass = true
intel_dns = false
intel_registries = false
intel_hn = false
intel_github = false

[crawl]
max_pages_per_domain = 10
max_depth = 2
domain_time_budget = 120
delay_seconds = 0.8
max_domains_per_cycle = 40
graph_expand_depth = 0

[browser]
browser_workers = 3
browser_batch_pages = 20
"""
