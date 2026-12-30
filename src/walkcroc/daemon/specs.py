"""Desired-state specs: TOML intent documents the reconciler converges to."""

from __future__ import annotations

import hashlib
import threading
import time
import tomllib
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from walkcroc.daemon import lifecycle

try:
    from watchfiles import watch as _watch_files
except Exception:  # pragma: no cover
    _watch_files = None  # type: ignore[assignment]  # optional watchfiles import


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
    orchestrates: tuple[str, ...] = ()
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
            "orchestrates": list(self.orchestrates),
            "behaviours": dict(self.behaviours),
            "caps": dict(self.caps),
        }


class SpecSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    kind: Literal[
        "hunt",
        "exhaust",
        "drain",
        "audit",
        "internship",
        "seed-forming",
        "information-harvesting",
    ] = "hunt"
    enabled: bool = True
    priority: int = 0
    completion: str = "continuous"

    @model_validator(mode="after")
    def _check_completion(self) -> SpecSection:
        ok = self.completion in (
            "continuous",
            "exhausted",
        ) or self.completion.startswith("until_emails:")
        if not ok:
            msg = f"unknown completion: {self.completion}"
            raise ValueError(msg)
        return self


class TargetsSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domains: list[str] = Field(default_factory=list)
    selectors: list[Literal["pending", "partial", "yielding", "browser_queue"]] = Field(
        default_factory=list
    )


class BehavioursSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    http: bool | None = None
    browser: bool | None = None
    clone: bool | None = None
    intel_dns: bool | None = None
    intel_registries: bool | None = None
    intel_hn: bool | None = None
    intel_seeds: bool | None = None
    intel_stage: bool | None = None
    intel_ats: bool | None = None
    intel_rerank: bool | None = None
    graphwalk: bool | None = None


class OrchestrateSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    runs: list[str] = Field(default_factory=list)


class CapsSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_pages_per_domain: int | None = None
    max_depth: int | None = None
    domain_time_budget: int | None = None
    delay_seconds: float | None = None
    max_domains_per_cycle: int | None = None
    graph_expand_depth: int | None = None
    browser_workers: int | None = None
    browser_batch_pages: int | None = None
    max_repos: int | None = None
    github_mode: str | None = None
    clone_orgs: list[str] | None = None
    max_domains_per_iteration: int | None = None
    workers: int | None = None
    seed_sources: list[str] | None = None
    seeds_window_from: str | None = None
    seeds_window_to: str | None = None
    http_transport: Literal["httpx", "curl_cffi"] | None = None


class SpecFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int
    spec: SpecSection | None = None
    targets: TargetsSection | None = None
    behaviours: BehavioursSection | None = None
    orchestrate: OrchestrateSection | None = None
    caps: CapsSection | None = None


def _format_errors(exc: ValidationError) -> list[str]:
    out: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err["loc"])
        out.append(f"{loc}: {err['msg']}")
    return out


def _load_model(text: str) -> tuple[SpecFile | None, list[str]]:
    try:
        raw = tomllib.loads(text)
    except Exception as e:
        return None, [f"unreadable spec: {type(e).__name__}: {e}"]
    try:
        model = SpecFile.model_validate(raw)
    except ValidationError as e:
        return None, _format_errors(e)
    if model.schema_version != 1:
        return None, ["schema_version must be 1"]
    return model, []


def _to_spec(model: SpecFile, text: str, source: str) -> Spec:
    header = model.spec or SpecSection()
    targets = model.targets or TargetsSection()
    behaviours = (
        model.behaviours.model_dump(exclude_none=True) if model.behaviours else {}
    )
    caps = model.caps.model_dump(exclude_none=True) if model.caps else {}
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    return Spec(
        name=header.name or Path(source).stem or "unnamed",
        kind=header.kind,
        enabled=header.enabled,
        priority=header.priority,
        completion=header.completion,
        domains=targets.domains,
        selectors=[str(s) for s in targets.selectors],
        behaviours=cast(dict[str, bool], behaviours),
        orchestrates=tuple(model.orchestrate.runs) if model.orchestrate else (),
        caps=caps,
        content_hash=digest,
        source=source,
    )


def parse_spec_text(text: str, source: str = "") -> tuple[Spec | None, list[str]]:
    model, errors = _load_model(text)
    if model is None:
        return None, errors
    return _to_spec(model, text, source), []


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

    def reload(self, stable_ok: bool = False) -> None:
        if not self.dir.exists():
            return
        for path in sorted(self.dir.glob("*.toml")):
            mtime = path.stat().st_mtime
            if self._mtimes.get(path) == mtime:
                continue
            self._load_one(path, mtime, stable_ok)

    def _load_one(self, path: Path, mtime: float, stable_ok: bool = False) -> None:
        now = time.time()
        pending = self._pending.get(path)
        if pending is None or pending[0] != mtime:
            self._pending[path] = (mtime, now)
            return
        if now - pending[1] < 1.0 and not stable_ok:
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
        if _watch_files is None:
            while not self.stop.wait(0.5):
                with suppress(Exception):
                    self.reload()
            return
        batches = _watch_files(
            str(self.dir),
            debounce=1000,
            step=200,
            recursive=False,
            yield_on_timeout=True,
        )
        for _changes in batches:
            if self.stop.is_set():
                break
            with suppress(Exception):
                self.reload(stable_ok=True)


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

[seeds]
sources = ["github_repos"]
max_per_source_per_cycle = 100
github_created_days = 1
github_max_pages_per_cycle = 3
ct_base_url = "https://issued.live/api/feed"
ct_validate = true
validate = true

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
respect_robots = true
link_seeding = true
link_seed_max_per_page = 10
link_seed_max_per_cycle = 200
link_seed_denylist = [
  "google.com", "googleapis.com", "gstatic.com", "facebook.com",
  "twitter.com", "x.com", "linkedin.com", "github.com", "youtube.com",
  "cloudflare.com", "akamai.com", "akamaiedge.net", "amazonaws.com",
  "cloudfront.net", "schema.org", "w3.org", "wikipedia.org", "archive.org",
]
scrape_timeout_seconds = 60
scrape_allow_private = false

[browser]
browser_workers = 3
browser_batch_pages = 20
browser_max_batches = 25
browser_provision = true
block_webgl = false
browser_settle_ms = 4000
browser_scroll_steps = 6
"""
