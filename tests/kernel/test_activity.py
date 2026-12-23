"""Activity window math: boundaries, bucketing and day labels."""

from __future__ import annotations

from datetime import UTC, datetime

from walkcroc.kernel.activity import bucket, day_labels, resolve_tz, windows

NOON = datetime(2026, 12, 20, 12, 0, tzinfo=UTC).timestamp()


def test_windows_align_to_local_midnight() -> None:
    win = windows(NOON, "UTC")
    assert datetime.fromtimestamp(win.today_start, UTC).hour == 0
    assert len(win.hour_starts) == 24
    assert len(win.week_starts) == 7
    assert win.week_start < win.today_start


def test_windows_shift_with_timezone() -> None:
    utc = windows(NOON, "UTC")
    tokyo = windows(NOON, "Asia/Tokyo")
    assert tokyo.today_start != utc.today_start
    assert day_labels(tokyo)[-1] == "2026-12-20"


def test_resolve_tz_falls_back_to_utc() -> None:
    assert resolve_tz("Asia/Tokyo") == "Asia/Tokyo"
    assert resolve_tz("Not/AZone") == "UTC"


def test_bucket_counts_by_boundary() -> None:
    starts = (100.0, 200.0, 300.0)
    assert bucket([99.0, 100.0, 150.0, 299.9, 300.0], starts) == [2, 1, 1]
    assert bucket([], starts) == [0, 0, 0]
