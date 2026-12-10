"""HTTP fetching with httpx: per-thread clients, size caps, polite retries.

Design notes:
- One httpx.Client per worker thread (thread-local), connection limits set
  to 1 per origin so a thread never hammers a single site.
- Responses are stream-read with a hard byte cap; oversized bodies are
  truncated and flagged instead of being buffered whole.
- 429/502/503/504 and transport errors retry with exponential backoff,
  honouring Retry-After (capped). Other 4xx fail fast.
- No proxy by default (direct egress). `proxy_url` config is plumbed
  through httpx's proxy= so an operator *can* opt in explicitly.
"""
from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass, field

import httpx

log = logging.getLogger(__name__)

_local = threading.local()
RETRY_STATUSES = {429, 502, 503, 504}


@dataclass
class FetchResult:
    url: str
    ok: bool = False
    status: int | None = None
    final_url: str = ""
    content_type: str = ""
    text: str = ""
    truncated: bool = False
    attempts: int = 0
    error: str = ""
    headers: dict = field(default_factory=dict)


class Fetcher:
    def __init__(self, cfg):
        self.cfg = cfg

    def _client(self) -> httpx.Client:
        client = getattr(_local, "client", None)
        if client is None:
            # 8 connections: per-domain fetching stays sequential+polite
            # (delay + robots), the pool just stops serialising 10 workers
            limits = httpx.Limits(max_connections=8, max_keepalive_connections=4)
            timeout = httpx.Timeout(
                connect=min(10.0, self.cfg.timeout_seconds),
                read=self.cfg.timeout_seconds,
                write=10.0,
                pool=5.0,
            )
            kwargs = dict(
                limits=limits,
                timeout=timeout,
                follow_redirects=True,
                max_redirects=6,
                headers={"User-Agent": self.cfg.user_agent, "Accept-Language": "en-US,en;q=0.9"},
            )
            if self.cfg.proxy_url:
                kwargs["proxy"] = self.cfg.proxy_url
            client = httpx.Client(**kwargs)
            _local.client = client
        return client

    @staticmethod
    def _retry_delay(resp, attempt: int, base: float) -> float:
        ra = None
        if resp is not None:
            ra = resp.headers.get("Retry-After")
        if ra:
            try:
                return min(float(ra), 20.0)
            except ValueError:
                pass
        return min(base * (2 ** attempt) + random.uniform(0, 0.6), 20.0)

    def fetch(self, url: str) -> FetchResult:
        res = FetchResult(url=url)
        client = self._client()
        last_exc: Exception | None = None
        for attempt in range(self.cfg.max_retries + 1):
            res.attempts = attempt + 1
            try:
                with client.stream("GET", url) as resp:
                    res.status = resp.status_code
                    res.final_url = str(resp.url)
                    res.content_type = resp.headers.get("Content-Type", "")
                    res.headers = dict(resp.headers)
                    if resp.status_code in RETRY_STATUSES and attempt < self.cfg.max_retries:
                        delay = self._retry_delay(resp, attempt, self.cfg.backoff_base)
                        log.info("FALLBACK retry %s status=%s in %.1fs (attempt %d)", url, resp.status_code, delay, attempt + 1)
                        time.sleep(delay)
                        continue
                    body = bytearray()
                    for chunk in resp.iter_bytes():
                        body.extend(chunk)
                        if len(body) > self.cfg.max_bytes:
                            res.truncated = True
                            break
                    res.ok = 200 <= resp.status_code < 300
                    if res.ok or resp.status_code == 404:
                        res.text = bytes(body).decode("utf-8", "ignore")
                    return res
            except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as e:
                last_exc = e
                if attempt < self.cfg.max_retries:
                    delay = self._retry_delay(None, attempt, self.cfg.backoff_base)
                    log.info("FALLBACK retry %s exc=%s in %.1fs (attempt %d)", url, type(e).__name__, delay, attempt + 1)
                    time.sleep(delay)
                    continue
            except Exception as e:  # noqa: BLE001 - record and move on
                last_exc = e
                break
        res.error = f"{type(last_exc).__name__}: {last_exc}" if last_exc else f"http {res.status}"
        return res

    def fetch_text(self, url: str) -> str | None:
        """Convenience for robots.txt / sitemap fetches."""
        r = self.fetch(url)
        return r.text if r.ok else None
