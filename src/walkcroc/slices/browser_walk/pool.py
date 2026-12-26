"""Browser worker pool: one Camoufox device per process."""

from __future__ import annotations

import multiprocessing as mp
import os
from contextlib import suppress
from multiprocessing.pool import Pool
from pathlib import Path
from typing import Any, Protocol, cast

from walkcroc.slices.browser_walk.deep import deep_walk
from walkcroc.slices.browser_walk.render import BrowserLike

_browser: Any = None
_browser_cm: Any = None
_proxy_url: str | None = None


class BrowserCM(Protocol):
    def __enter__(self) -> BrowserLike:
        raise NotImplementedError

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        del exc_type, exc, tb
        raise NotImplementedError


def _browser_kwargs(
    proxy_url: str | None = None,
    profile: dict[str, Any] | None = None,
    block_webgl: bool = False,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "headless": True,
        "humanize": True,
        "os": "linux",
        "locale": "en-US",
    }
    if proxy_url:
        kwargs["proxy"] = {"server": proxy_url}
    if profile:
        width = profile.get("viewport_w")
        height = profile.get("viewport_h")
        if isinstance(width, int) and isinstance(height, int):
            kwargs["viewport"] = {"width": width, "height": height}
        locale = profile.get("locale")
        if isinstance(locale, str) and locale:
            kwargs["locale"] = locale
    if block_webgl:
        kwargs["block_webgl"] = True
        kwargs["i_know_what_im_doing"] = True
    return kwargs


def open_browser(
    proxy_url: str | None = None,
    profile: dict[str, Any] | None = None,
    block_webgl: bool = False,
) -> BrowserCM:
    from walkcroc.slices.browser_walk.engine import browser_present, launcher_class

    if not browser_present():
        msg = "browser binary missing; refusing launch (provision via boot)"
        raise RuntimeError(msg)
    launcher = launcher_class()
    return cast(BrowserCM, launcher(**_browser_kwargs(proxy_url, profile, block_webgl)))


def init_browser_worker(proxy_url: str | None = None) -> None:
    global _browser, _browser_cm, _proxy_url
    _proxy_url = proxy_url
    _browser_cm = open_browser(proxy_url)
    _browser = _browser_cm.__enter__()


def reset_browser() -> None:
    global _browser, _browser_cm
    with suppress(Exception):
        if _browser_cm is not None:
            _browser_cm.__exit__(None, None, None)
    _browser_cm = None
    _browser = None
    init_browser_worker()


def _closed(recs: list[dict[str, Any]]) -> bool:
    return any("has been closed" in str(r.get("error") or "") for r in recs)


def _error_rec(domain: str, e: Exception) -> dict[str, Any]:
    return {
        "domain": domain,
        "url": f"https://{domain}/",
        "attempts": 2,
        "errors": [str(e)[:200]],
        "error": str(e)[:200],
        "emails": [],
    }


def pool_deep(task: tuple[str, ...]) -> list[dict[str, Any]]:
    domain = str(task[0])
    max_pages = int(task[1])
    budget = int(task[2])
    start_url = task[3] or None
    capture = task[4] if len(task) > 4 else None
    capture_dir = Path(capture) if capture else None
    settle_ms = float(task[5]) if len(task) > 5 and task[5] else 4000
    scroll_steps = int(task[6]) if len(task) > 6 and task[6] else 6
    try:
        recs = deep_walk(
            _browser,
            domain,
            max_pages,
            budget,
            None,
            start_url,
            seed=os.getpid(),
            capture_dir=capture_dir,
            settle_ms=settle_ms,
            scroll_steps=scroll_steps,
        )
    except Exception as e:
        recs = [_error_rec(domain, e)]
    if _closed(recs):
        reset_browser()
        respawned = False
        with suppress(Exception):
            recs = deep_walk(
                _browser,
                domain,
                max_pages,
                budget,
                None,
                start_url,
                seed=os.getpid(),
                capture_dir=capture_dir,
            )
            respawned = True
        if respawned:
            for rec in recs:
                rec["respawned"] = True
    for rec in recs:
        rec["worker"] = os.getpid()
    return recs


def browser_pool(n: int, proxy_url: str | None = None) -> Pool:
    return mp.get_context("fork").Pool(
        processes=n, initializer=init_browser_worker, initargs=(proxy_url,)
    )
