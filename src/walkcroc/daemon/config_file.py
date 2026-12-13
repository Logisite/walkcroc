"""Live config file: TOML schema, validation, and change classification."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from walkcroc.daemon import policy
from walkcroc.kernel.config import CrawlConfig

# section -> {key: kind} ; kinds: int, float, bool, str
SCHEMA: dict[str, dict[str, str]] = {
    "daemon": {"host": "str", "port": "int", "mode": "str"},
    "crawl": {
        "max_pages_per_domain": "int",
        "max_depth": "int",
        "domain_time_budget": "int",
        "delay_seconds": "float",
        "max_domains_per_cycle": "int",
        "graph_expand_depth": "int",
    },
    "clone": {
        "orgs": "strlist",
        "max_repos": "int",
        "github_mode": "str",
    },
    "browser": {"browser_workers": "int", "browser_batch_pages": "int"},
    "toggles": {
        "http_lane": "bool",
        "browser_lane": "bool",
        "clone_lane": "bool",
        "deepen_pass": "bool",
        "intel_dns": "bool",
        "intel_registries": "bool",
        "intel_hn": "bool",
        "intel_github": "bool",
    },
}

RANGES: dict[str, tuple[float, float]] = {
    "crawl.max_pages_per_domain": (1, 10_000),
    "crawl.max_depth": (0, 100),
    "crawl.domain_time_budget": (1, 86_400),
    "crawl.delay_seconds": (0, 60),
    "crawl.max_domains_per_cycle": (1, 10_000),
    "browser.browser_workers": (1, 16),
    "daemon.port": (1, 65_535),
    "crawl.graph_expand_depth": (0, 10),
    "clone.max_repos": (1, 500),
}


@dataclass
class Classified:
    applicable: dict[str, Any] = field(default_factory=dict)
    restart_required: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _kind_ok(value: object, kind: str) -> bool:
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "strlist":
        if not isinstance(value, list):
            return False
        return all(isinstance(v, str) for v in cast(list[object], value))
    return isinstance(value, str)


def _validate_value(dotted: str, value: object, result: Classified) -> bool:
    kind = SCHEMA[dotted.partition(".")[0]].get(dotted.partition(".")[2])
    if kind is None:
        result.errors.append(f"unknown key: {dotted}")
        return False
    if not _kind_ok(value, kind):
        result.errors.append(f"wrong type for {dotted}: expected {kind}")
        return False
    bounds = RANGES.get(dotted)
    numeric = isinstance(value, (int, float)) and not isinstance(value, bool)
    if (
        bounds is not None
        and numeric
        and not (bounds[0] <= float(cast(Any, value)) <= bounds[1])
    ):
        result.errors.append(f"out of range: {dotted}={value}")
        return False
    if dotted == "daemon.mode" and value not in ("cycle", "reconcile", "auto"):
        result.errors.append(f"invalid daemon.mode: {value}")
        return False
    return True


def _classify_section(section: str, values: dict[str, Any], result: Classified) -> None:
    for key, value in values.items():
        dotted = f"{section}.{key}"
        if not _validate_value(dotted, value, result):
            continue
        if dotted in policy.RESTART_REQUIRED_FIELDS:
            result.restart_required.append(dotted)
        else:
            result.applicable[dotted] = value


def load_config_file(path: Path) -> Classified:
    result = Classified()
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:
        result.errors.append(f"unreadable config: {type(e).__name__}: {e}")
        return result
    for section, values in data.items():
        if section not in SCHEMA:
            result.errors.append(f"unknown section: {section}")
            continue
        if not isinstance(values, dict):
            result.errors.append(f"section is not a table: {section}")
            continue
        _classify_section(section, cast(dict[str, Any], values), result)
    return result


def apply_to_config(cfg: CrawlConfig, applicable: dict[str, Any]) -> dict[str, Any]:
    """Apply dotted section.key values; return {dotted: [old, new]}."""
    changed: dict[str, Any] = {}
    for dotted, value in applicable.items():
        _section, _sep, key = dotted.partition(".")
        if dotted == "clone.orgs":
            key = "clone_orgs"
        old = getattr(cfg, key, None)
        if old != value:
            setattr(cfg, key, value)
            changed[dotted] = [old, value]
    return changed
