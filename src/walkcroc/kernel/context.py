"""Slice context: the ports every slice receives, built by bootstrap."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.frontier import Frontier
from walkcroc.kernel.graph import GraphDB
from walkcroc.kernel.scheduling import is_junk_email, reclassify


class BrowserFleetPort(Protocol):
    def map_tasks(
        self,
        tasks: Sequence[tuple[Any, ...]],
        stop: threading.Event,
    ) -> list[list[dict[str, Any]]] | None: ...


@dataclass
class SliceResult:
    pages: int = 0
    emails: int = 0
    errors: int = 0
    skipped: int = 0


@dataclass
class SliceContext:
    graph: GraphDB
    frontier: Frontier
    seeds: set[str]
    config: CrawlConfig
    out_dir: Path
    deep_domains: list[str] = field(default_factory=list)
    stop: threading.Event = field(default_factory=threading.Event)
    processes: set[subprocess.Popen[str]] = field(default_factory=set)
    browser_fleet: BrowserFleetPort | None = None
    metrics: dict[str, Any] = field(default_factory=dict)
    _known_cache: dict[str, bool] = field(default_factory=dict, repr=False)

    def close(self) -> None:
        self.frontier.close()
        self.graph.close()

    def deposit_email(
        self,
        email: str,
        source_url: str,
        person: str | None = None,
        person_kind: str = "person",
    ) -> bool:
        email = email.lower()
        if is_junk_email(email):
            return False
        kind = reclassify(email, self._targets_for(email))
        if kind in ("generic", "placeholder"):
            return False
        email_props = {"kind": kind}
        if person:
            self.graph.add_edge(
                person_kind,
                person,
                "has_email",
                "email",
                email,
                source_url,
                dst_props=email_props,
            )
        self.graph.add_edge(
            "page",
            source_url,
            "found_on",
            "email",
            email,
            source_url,
            dst_props=email_props,
        )
        return True

    def _targets_for(self, email: str) -> set[str]:
        """Seeds plus the frontier-registered domain of this address.

        Registered-but-not-seed domains (found by expansion) are targets
        too: their people's mailboxes are personal, not third-party.
        """
        domain = email.partition("@")[2].rstrip(".")
        known = self._known_cache.get(domain)
        if known is None:
            known = self.frontier.known_domain(domain)
            self._known_cache[domain] = known
        if known:
            return self.seeds | {domain}
        return self.seeds

    def log_failure(
        self, lane: str, url: str, error: str, domain: str = "", attempt: int = 1
    ) -> None:
        entry = {
            "ts": time.time(),
            "lane": lane,
            "domain": domain,
            "url": url,
            "attempt": attempt,
            "error": str(error)[:300],
        }
        with (self.out_dir / "failures.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
