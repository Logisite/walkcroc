"""Browser worker processes: task execution loops for the fleet."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from contextlib import suppress
from multiprocessing.queues import Queue
from multiprocessing.synchronize import Event as MpEvent
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from walkcroc.slices.browser_walk import BrowserLike

Task = tuple[str, ...]
WorkerFn = Callable[[Task], list[dict[str, Any]]]


class Target(Protocol):
    value: int


def close_fds(fds: tuple[int, ...]) -> None:
    for fd in fds:
        with suppress(OSError):
            os.close(fd)


def run_browser_task(
    browser: BrowserLike,
    task: tuple[Any, ...],
    proxy_url: str | None,
    seed: int,
) -> list[dict[str, Any]]:
    from walkcroc.slices.browser_walk import deep_walk

    items = list(task)
    domain = str(items[0])
    capture = items[4] if len(items) > 4 else None
    capture_dir = Path(capture) if capture else None
    settle_ms = float(items[5]) if len(items) > 5 and items[5] else 4000
    scroll_steps = int(items[6]) if len(items) > 6 and items[6] else 6
    start_url = items[3] if isinstance(items[3], str) else None
    if proxy_url:
        from walkcroc.kernel.fetch.proxyguard import probe_endpoint

        if not probe_endpoint(proxy_url, timeout=1.0):
            return [
                {
                    "domain": domain,
                    "url": start_url or f"https://{domain}/",
                    "attempts": 0,
                    "errors": ["proxy_unavailable"],
                    "error": "proxy_unavailable",
                    "emails": [],
                }
            ]
    try:
        return deep_walk(
            browser,
            domain,
            int(items[1]),
            int(items[2]),
            None,
            start_url,
            seed=seed,
            capture_dir=capture_dir,
            settle_ms=settle_ms,
            scroll_steps=scroll_steps,
        )
    except Exception as e:
        return [
            {
                "domain": domain,
                "url": start_url or f"https://{domain}/",
                "attempts": 2,
                "errors": [str(e)[:200]],
                "error": str(e)[:200],
                "emails": [],
            }
        ]


def real_worker_loop(
    index: int,
    task_q: Queue[Any],
    result_q: Queue[Any],
    target: Target,
    shutdown: MpEvent,
    close_fds_to_close: tuple[int, ...] = (),
    proxy_url: str | None = None,
    seed: int = 0,
    profile: dict[str, Any] | None = None,
    block_webgl: bool = False,
) -> None:
    close_fds(close_fds_to_close)
    from walkcroc.slices.browser_walk import open_browser

    cm: Any = None
    browser: BrowserLike | None = None
    while not shutdown.is_set():
        if index >= int(target.value):
            break
        item = None
        with suppress(Exception):
            item = task_q.get(timeout=0.5)
        if item is None:
            continue
        if cm is None:
            try:
                cm = open_browser(proxy_url, profile, block_webgl)
                browser = cm.__enter__()
            except Exception as e:
                cm = None
                sys.stderr.write(f"browser launch failed: {e}\n")
                task_q.put(item)
                shutdown.wait(1.0)
                continue
        batch_id, seq, task = item
        recs = run_browser_task(browser, task, proxy_url, seed)
        result_q.put((batch_id, seq, index, recs))
    if cm is not None:
        with suppress(Exception):
            cm.__exit__(None, None, None)


def fake_worker_loop(
    index: int,
    task_q: Queue[Any],
    result_q: Queue[Any],
    target: Target,
    shutdown: MpEvent,
    worker_fn: WorkerFn,
    close_fds_to_close: tuple[int, ...] = (),
    seed: int = 0,
    profile: dict[str, Any] | None = None,
) -> None:
    del seed, profile
    close_fds(close_fds_to_close)
    while not shutdown.is_set():
        if index >= int(target.value):
            break
        item = None
        with suppress(Exception):
            item = task_q.get(timeout=0.5)
        if item is None:
            continue
        batch_id, seq, task = item
        result_q.put((batch_id, seq, index, worker_fn(task)))
