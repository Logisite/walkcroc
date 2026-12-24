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
import threading
import time
import zlib
from dataclasses import dataclass, field
from typing import Any, cast

import httpx

try:
    from curl_cffi import requests as _curl_requests
except Exception:  # pragma: no cover
    _curl_requests = None  # type: ignore[assignment]  # optional curl_cffi import

from walkcroc.kernel.config import CrawlConfig
from walkcroc.kernel.fetch.extract import extract_document
from walkcroc.kernel.fetch.extract.pdf import is_pdf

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
    body: bytes = b""
    text: str = ""
    truncated: bool = False
    attempts: int = 0
    error: str = ""
    headers: dict[str, str] = field(default_factory=dict)


class Fetcher:
    def __init__(self, cfg: CrawlConfig) -> None:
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
            kwargs: dict[str, Any] = {
                "limits": limits,
                "timeout": timeout,
                "follow_redirects": True,
                "max_redirects": 6,
                "headers": {
                    "User-Agent": self.cfg.user_agent,
                    "Accept-Language": "en-US,en;q=0.9",
                },
            }
            if self.cfg.proxy_url:
                kwargs["proxy"] = self.cfg.proxy_url
            client = httpx.Client(**kwargs)
            _local.client = client
        return client

    @staticmethod
    def _retry_delay(
        resp: httpx.Response | None, attempt: int, base: float, url: str = ""
    ) -> float:
        ra = None
        if resp is not None:
            ra = resp.headers.get("Retry-After")
        if ra:
            try:
                return min(float(ra), 20.0)
            except ValueError:
                pass
        jitter = (zlib.crc32(f"{url}:{attempt}".encode()) % 60) / 100.0
        return min(base * (2**attempt) + jitter, 20.0)

    def _stream_body(self, resp: httpx.Response) -> tuple[bytes, bool]:
        body = bytearray()
        truncated = False
        for chunk in resp.iter_bytes():
            body.extend(chunk)
            if len(body) > self.cfg.max_bytes:
                truncated = True
                break
        return bytes(body), truncated

    def _curl_session(self) -> object:
        session: Any = getattr(_local, "curl_session", None)
        if session is None and _curl_requests is not None:
            session = cast(Any, _curl_requests.Session(impersonate="chrome"))
            _local.curl_session = session
        return session

    def _fetch_curl(self, url: str) -> FetchResult | None:
        session_obj = self._curl_session()
        if session_obj is None:
            return None
        session = cast(Any, session_obj)
        try:
            resp = session.get(
                url, timeout=self.cfg.timeout_seconds, allow_redirects=True
            )
        except Exception as e:
            log.info("FALLBACK curl_cffi failed %s exc=%s", url, type(e).__name__)
            return None
        body = bytes(resp.content)
        truncated = len(body) > self.cfg.max_bytes
        if truncated:
            body = body[: self.cfg.max_bytes]
        status = int(resp.status_code)
        content_type = str(resp.headers.get("Content-Type", ""))
        readable = 200 <= status < 300 or status == 404
        return FetchResult(
            url=url,
            ok=200 <= status < 300,
            status=status,
            final_url=str(resp.url),
            content_type=content_type,
            body=body,
            text=self._result_text(content_type, body) if readable else "",
            truncated=truncated,
            attempts=1,
            headers=dict(resp.headers),
        )

    def fetch(self, url: str) -> FetchResult:
        if getattr(self.cfg, "http_transport", "httpx") == "curl_cffi":
            curled = self._fetch_curl(url)
            if curled is not None:
                return curled
        return self._fetch_httpx(url)

    def _fetch_httpx(self, url: str) -> FetchResult:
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
                    if (
                        resp.status_code in RETRY_STATUSES
                        and attempt < self.cfg.max_retries
                    ):
                        delay = self._retry_delay(
                            resp, attempt, self.cfg.backoff_base, url
                        )
                        log.info(
                            "FALLBACK retry %s status=%s in %.1fs (attempt %d)",
                            url,
                            resp.status_code,
                            delay,
                            attempt + 1,
                        )
                        time.sleep(delay)
                        continue
                    body, res.truncated = self._stream_body(resp)
                    res.body = body
                    res.ok = 200 <= resp.status_code < 300
                    if res.ok or resp.status_code == 404:
                        res.text = self._result_text(res.content_type, body)
                    return res
            except (
                httpx.TimeoutException,
                httpx.ConnectError,
                httpx.NetworkError,
            ) as e:
                last_exc = e
                if attempt < self.cfg.max_retries:
                    delay = self._retry_delay(None, attempt, self.cfg.backoff_base, url)
                    log.info(
                        "FALLBACK retry %s exc=%s in %.1fs (attempt %d)",
                        url,
                        type(e).__name__,
                        delay,
                        attempt + 1,
                    )
                    time.sleep(delay)
                    continue
            except Exception as e:
                last_exc = e
                break
        res.error = (
            f"{type(last_exc).__name__}: {last_exc}"
            if last_exc
            else f"http {res.status}"
        )
        return res

    def _result_text(self, content_type: str, body: bytes) -> str:
        # Transport only: PDFs carry bytes for the extract dispatch to
        # parse exactly once; text stays empty rather than decoded garbage.
        if is_pdf(content_type, body):
            return ""
        return body.decode("utf-8", "ignore")

    def fetch_text(self, url: str) -> str | None:
        """Convenience for robots.txt / sitemap fetches."""
        r = self.fetch(url)
        if not r.ok:
            return None
        if is_pdf(r.content_type, r.body):
            return extract_document(
                r.content_type,
                r.body,
                "",
                max_pdf_pages=int(getattr(self.cfg, "pdf_max_pages", 50)),
            ).text
        return r.text
