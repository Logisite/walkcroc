"""Calendar windows and activity buckets shared by stats and watch."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class Windows:
    """Epoch boundaries for today's hours and the trailing week in one zone."""

    tz: ZoneInfo
    today_start: float
    hour_starts: tuple[float, ...]
    week_starts: tuple[float, ...]

    @property
    def week_start(self) -> float:
        return self.week_starts[0]


def resolve_tz(name: str) -> str:
    """Return a usable zone name, falling back to UTC for unknown names."""
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return "UTC"
    return name


def windows(now: float, tz_name: str) -> Windows:
    tz = ZoneInfo(resolve_tz(tz_name))
    midnight = datetime.fromtimestamp(now, tz).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    hour_starts = tuple((midnight + timedelta(hours=h)).timestamp() for h in range(24))
    week_starts = tuple(
        (midnight - timedelta(days=d)).timestamp() for d in range(6, -1, -1)
    )
    return Windows(
        tz=tz,
        today_start=midnight.timestamp(),
        hour_starts=hour_starts,
        week_starts=week_starts,
    )


def bucket(values: Iterable[float], starts: tuple[float, ...]) -> list[int]:
    """Count values into the boundary slots they fall in; before-start is out."""
    counts = [0] * len(starts)
    for value in values:
        slot = bisect_right(starts, value) - 1
        if slot >= 0:
            counts[slot] += 1
    return counts


def day_labels(win: Windows) -> list[str]:
    return [
        datetime.fromtimestamp(start, win.tz).strftime("%Y-%m-%d")
        for start in win.week_starts
    ]
