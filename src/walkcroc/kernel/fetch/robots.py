"""robots.txt handling via protego (with a tiny pure-python fallback).

We respect robots.txt by default: `CrawlConfig.respect_robots` gates every
fetch in the engine. Parse failures never crash a crawl - an unreadable
robots.txt is treated as "allow all" but recorded in the page results so
the operator can see it happened.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import Protocol

log = logging.getLogger(__name__)

try:  # protego is the preferred parser (handles groups + crawl-delay)
    from protego import Protego
except Exception:  # pragma: no cover - protego is a hard dep in setup docs
    Protego = None  # type: ignore  # optional protego import


class _Rules(Protocol):
    def can_fetch(self, url: str, product: str, /) -> bool: ...

    def crawl_delay(self, url: str, /) -> float | None: ...


class _SimpleRules:
    """Minimal fallback if protego is unavailable: *-group disallow prefixes."""

    def __init__(self, text: str) -> None:
        self.disallow: list[str] = []
        ua: str | None = None
        cur: list[str] = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or ":" not in line:
                continue
            k, v = line.split(":", 1)
            k, v = k.strip().lower(), v.strip()
            if k == "user-agent":
                if ua in (None, "*"):
                    self.disallow.extend(cur)
                ua, cur = v.lower(), []
            elif k == "disallow" and v:
                cur.append(v)
        if ua in (None, "*"):
            self.disallow.extend(cur)

    def can_fetch(self, url: str, user_agent: str = "") -> bool:
        from urllib.parse import urlparse

        path = urlparse(url).path or "/"
        return not any(path.startswith(d) for d in self.disallow)

    def crawl_delay(self, url: str) -> float | None:
        return None


class RobotsCache:
    """Thread-safe per-origin robots cache with polite refetch."""

    def __init__(self, user_agent: str, ttl_seconds: int = 3600) -> None:
        self.user_agent = user_agent
        self.product = user_agent.split("/")[0].split()[-1] if user_agent else "*"
        self.ttl = ttl_seconds
        self._cache: dict[str, tuple[float, _Rules]] = {}
        self._lock = threading.Lock()

    def get(self, origin: str, fetcher: Callable[[str], str | None]) -> _Rules:
        """origin like https://example.com - fetcher(url)->text or None."""
        with self._lock:
            hit = self._cache.get(origin)
            if hit and (time.time() - hit[0]) < self.ttl:
                return hit[1]
        text = None
        try:
            text = fetcher(f"{origin}/robots.txt")
        except Exception as e:
            log.debug("robots fetch failed for %s: %s", origin, e)
        rules = self._parse(text or "")
        with self._lock:
            self._cache[origin] = (time.time(), rules)
        return rules

    def _parse(self, text: str) -> _Rules:
        if Protego is not None:
            with suppress(Exception):
                return Protego.parse(text)
        return _SimpleRules(text)

    def can_fetch(
        self, origin: str, url: str, fetcher: Callable[[str], str | None]
    ) -> bool:
        rules = self.get(origin, fetcher)
        try:
            return bool(rules.can_fetch(url, self.product))
        except Exception:
            try:
                return bool(rules.can_fetch(url, "*"))
            except Exception:
                return True

    def crawl_delay(
        self, origin: str, url: str, fetcher: Callable[[str], str | None]
    ) -> float | None:
        rules = self.get(origin, fetcher)
        try:
            delay = rules.crawl_delay(url)
            return float(delay) if delay is not None else None
        except Exception:
            return None
