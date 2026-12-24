"""Page rendering helpers: email extraction from a live page."""

from __future__ import annotations

import re
from contextlib import suppress
from typing import Protocol, cast

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class PageLike(Protocol):
    url: str

    def inner_text(self, selector: str) -> str:
        raise NotImplementedError

    def evaluate(self, expr: str) -> object:
        raise NotImplementedError

    def title(self) -> str:
        raise NotImplementedError

    def set_default_timeout(self, timeout: float) -> None:
        raise NotImplementedError

    def wait_for_timeout(self, timeout: float) -> None:
        raise NotImplementedError

    def wait_for_load_state(self, state: str, timeout_ms: float = ...) -> None:
        raise NotImplementedError

    def wait_for_selector(self, selector: str, timeout_ms: float = ...) -> None:
        raise NotImplementedError

    def goto(self, url: str, wait_until: str = ..., timeout: float = ...) -> object:
        raise NotImplementedError

    def screenshot(self, path: str) -> None:
        del path
        raise NotImplementedError

    def content(self) -> str:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class ContextLike(Protocol):
    def new_page(self) -> PageLike:
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class BrowserLike(Protocol):
    def new_context(self) -> ContextLike:
        raise NotImplementedError


def cf_decode(hexstr: str) -> str:
    try:
        key = int(hexstr[:2], 16)
        return "".join(
            chr(key ^ int(hexstr[i : i + 2], 16)) for i in range(2, len(hexstr), 2)
        )
    except Exception:
        return ""


def page_emails(page: PageLike) -> set[str]:
    emails = set(EMAIL_RE.findall(page.inner_text("body")[:30000]))
    with suppress(Exception):
        mailtos = cast(
            list[object],
            page.evaluate(
                "() => Array.from(document.querySelectorAll('a[href^=\"mailto:\"]'))"
                ".map(a => a.getAttribute('href'))"
            )
            or [],
        )
        for m in mailtos:
            if isinstance(m, str):
                emails.update(EMAIL_RE.findall(m))
    with suppress(Exception):
        hashes = cast(
            list[object],
            page.evaluate(
                "() => Array.from(document.querySelectorAll('[data-cfemail]'))"
                ".map(e => e.getAttribute('data-cfemail'))"
            )
            or [],
        )
        for h in hashes:
            if isinstance(h, str):
                d = cf_decode(h)
                if "@" in d:
                    emails.add(d)
    return emails
