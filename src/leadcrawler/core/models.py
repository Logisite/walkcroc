"""Pydantic boundary models for the crawler.

Config, fetch results, extraction output, and JSONL page records are
validated/serialised through these models so bad values fail loudly at
the edge instead of corrupting the graph or the append-only logs.
Engine internals keep using plain dataclasses/dicts for speed; these
models are the contracts at I/O boundaries (CLI -> config, fetcher ->
engine, engine -> results.jsonl).
"""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator


class EmailHit(BaseModel):
    """One classified email found on a page."""

    model_config = ConfigDict(extra="ignore")

    email: str
    kind: str = "generic"        # personal | generic | personal_freemail | third_party | placeholder
    source: str = "text"         # text | mailto | cfemail | obfuscated
    context: str = ""


class FetchOutcome(BaseModel):
    """Normalised result of one HTTP fetch (fetcher -> engine)."""

    model_config = ConfigDict(extra="ignore")

    url: str
    ok: bool = False
    status: int | None = None
    final_url: str = ""
    content_type: str = ""
    truncated: bool = False
    attempts: int = 0
    error: str = ""


class PageRecord(BaseModel):
    """One results.jsonl line (append-only log)."""

    model_config = ConfigDict(extra="ignore")

    ts: float = 0.0
    domain: str = ""
    url: str = ""
    final_url: str = ""
    status: int | None = None
    depth: int = 0
    truncated: bool = False
    attempts: int = 0
    error: str | None = None
    title: str = ""
    emails: list[EmailHit] = Field(default_factory=list)
    links_enqueued: int = 0

    @field_validator("url", "domain", mode="before")
    @classmethod
    def _strip(cls, v):
        return str(v).strip() if v is not None else ""


class CrawlSettings(BaseModel):
    """Validated view over CrawlConfig values that cross layer boundaries.

    The engine still reads the dataclass config directly; this model is
    what `model_validate` runs over env/CLI-derived dicts before they
    become a config, so typos and out-of-range values fail at startup.
    """

    model_config = ConfigDict(extra="ignore")

    workers: int = Field(default=16, ge=1, le=256)
    max_pages_per_domain: int = Field(default=10, ge=1, le=500)
    max_depth: int = Field(default=2, ge=0, le=6)
    delay_seconds: float = Field(default=0.8, ge=0.0, le=60.0)
    domain_time_budget: int = Field(default=120, ge=10, le=3600)
    timeout_seconds: float = Field(default=25.0, gt=0, le=120.0)
    max_bytes: int = Field(default=2_000_000, ge=10_000, le=50_000_000)
    max_retries: int = Field(default=2, ge=0, le=8)
    respect_robots: bool = True
    out_dir: Path = Path("/root/projects/internship/leads/crawl-output")
    github_mode: str = Field(default="api", pattern="^(api|clone|both)$")
    graph_expand_depth: int = Field(default=0, ge=0, le=4)

    @field_validator("github_mode", mode="before")
    @classmethod
    def _lower_mode(cls, v):
        return str(v).lower().strip() if v is not None else v
