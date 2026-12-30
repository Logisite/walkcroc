"""Live config file: Pydantic schema, validation, and change classification."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from walkcroc.daemon import policy
from walkcroc.kernel.config import CrawlConfig


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DaemonCfg(_Strict):
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65_535)
    mode: Literal["cycle", "reconcile", "auto"] | None = None
    timezone: str | None = None
    min_free_mb: int | None = Field(default=None, ge=0, le=100_000)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as e:
            msg = f"unknown timezone: {value}"
            raise ValueError(msg) from e
        return value


class CrawlCfg(_Strict):
    max_pages_per_domain: int | None = Field(default=None, ge=1, le=10_000)
    max_depth: int | None = Field(default=None, ge=0, le=100)
    domain_time_budget: int | None = Field(default=None, ge=1, le=86_400)
    delay_seconds: float | None = Field(default=None, ge=0, le=60)
    max_domains_per_cycle: int | None = Field(default=None, ge=1, le=10_000)
    graph_expand_depth: int | None = Field(default=None, ge=0, le=10)
    http_transport: Literal["httpx", "curl_cffi"] | None = None
    respect_robots: bool | None = None
    with_commoncrawl: bool | None = None
    link_seeding: bool | None = None
    link_seed_max_per_page: int | None = Field(default=None, ge=0, le=10_000)
    link_seed_max_per_cycle: int | None = Field(default=None, ge=0, le=1_000_000)
    link_seed_denylist: list[str] | None = None
    pdf_max_pages: int | None = Field(default=None, ge=1, le=10_000)
    scrape_timeout_seconds: float | None = Field(default=None, ge=1, le=600)
    scrape_allow_private: bool | None = None


class CloneCfg(_Strict):
    orgs: list[str] | None = None
    max_repos: int | None = Field(default=None, ge=1, le=500)
    github_mode: str | None = None
    github_web_url: str | None = None
    keep_clones: bool | None = None


class BrowserCfg(_Strict):
    browser_workers: int | None = Field(default=None, ge=1, le=16)
    browser_batch_pages: int | None = Field(default=None, ge=1, le=10_000)
    browser_max_batches: int | None = Field(default=None, ge=1, le=1000)
    browser_provision: bool | None = None
    block_webgl: bool | None = None
    browser_settle_ms: int | None = Field(default=None, ge=0, le=60_000)
    browser_scroll_steps: int | None = Field(default=None, ge=0, le=100)
    capture_on_failure: bool | None = None


class ProfileCfg(_Strict):
    name: str
    seed: int | None = None
    viewport_w: int | None = Field(default=None, ge=200, le=4000)
    viewport_h: int | None = Field(default=None, ge=200, le=4000)
    locale: str | None = None
    proxy_alias: str | None = None


class TogglesCfg(_Strict):
    http_lane: bool | None = None
    browser_lane: bool | None = None
    clone_lane: bool | None = None
    deepen_pass: bool | None = None
    intel_dns: bool | None = None
    intel_registries: bool | None = None
    intel_hn: bool | None = None
    intel_github: bool | None = None


class ProxyEndpoint(_Strict):
    alias: str
    url: str


class SeedsCfg(_Strict):
    sources: list[str] | None = None
    max_per_source_per_cycle: int | None = Field(default=None, ge=1, le=10_000)
    github_created_days: int | None = Field(default=None, ge=1, le=365)
    github_max_pages_per_cycle: int | None = Field(default=None, ge=1, le=100)
    github_api_url: str | None = None
    ct_base_url: str | None = None
    ct_validate: bool | None = None
    validate: bool | None = None
    product_hunt_base_url: str | None = None
    product_hunt_max: int | None = Field(default=None, ge=1, le=100)
    product_hunt_order: str | None = None
    job_board_slugs: list[str] | None = None
    job_board_max_per_cycle: int | None = Field(default=None, ge=1, le=1000)
    formd_base_url: str | None = None
    formd_tlds: list[str] | None = None
    formd_max_per_cycle: int | None = Field(default=None, ge=1, le=1000)
    commoncrawl_base_url: str | None = None
    commoncrawl_tlds: list[str] | None = None


class ProxyCfg(_Strict):
    endpoints: list[ProxyEndpoint] | None = None


class ConfigFile(_Strict):
    daemon: DaemonCfg | None = None
    crawl: CrawlCfg | None = None
    clone: CloneCfg | None = None
    browser: BrowserCfg | None = None
    toggles: TogglesCfg | None = None
    seeds: SeedsCfg | None = None
    proxy: ProxyCfg | None = None
    profiles: list[ProfileCfg] | None = None


@dataclass
class Classified:
    applicable: dict[str, Any] = field(default_factory=dict)
    restart_required: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _format_errors(exc: ValidationError) -> list[str]:
    out: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err["loc"])
        out.append(f"{loc}: {err['msg']}")
    return out


def load_config_file(path: Path) -> Classified:
    result = Classified()
    try:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as e:
        result.errors.append(f"unreadable config: {type(e).__name__}: {e}")
        return result
    try:
        model = ConfigFile.model_validate(data)
    except ValidationError as e:
        result.errors.extend(_format_errors(e))
        return result
    dumped: dict[str, Any] = model.model_dump(exclude_none=True)
    for section, values in dumped.items():
        if section == "profiles":
            result.applicable["profiles.profiles"] = values
            continue
        if not isinstance(values, dict):
            continue
        section_values = cast(dict[str, Any], values)
        for key, value in section_values.items():
            dotted = f"{section}.{key}"
            if dotted in policy.RESTART_REQUIRED_FIELDS:
                result.restart_required.append(dotted)
            else:
                result.applicable[dotted] = value
    return result


def apply_to_config(cfg: CrawlConfig, applicable: dict[str, Any]) -> dict[str, Any]:
    """Apply dotted section.key values; return {dotted: [old, new]}."""
    changed: dict[str, Any] = {}
    for dotted, value in applicable.items():
        _section, _sep, key = dotted.partition(".")
        if dotted == "clone.orgs":
            key = "clone_orgs"
        if dotted == "proxy.endpoints":
            key = "proxy_endpoints"
        if dotted == "profiles.profiles":
            key = "browser_profiles"
        if dotted == "seeds.sources":
            key = "seed_discovery_sources"
        elif dotted.startswith("seeds."):
            key = (
                "seeds_" + dotted[6:]
                if dotted == "seeds.max_per_source_per_cycle"
                else dotted[6:]
            )
        old = getattr(cfg, key, None)
        if old != value:
            setattr(cfg, key, value)
            changed[dotted] = [old, value]
    return changed
