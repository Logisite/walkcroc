"""Today block counts calendar-day rows and excludes backdated ones."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

from walkcroc.daemon import app
from walkcroc.daemon.app import today

NOON = datetime(2026, 12, 20, 12, 0, tzinfo=UTC).timestamp()
HOUR_AGO = NOON - 3600
TEN_DAYS_AGO = NOON - 10 * 86_400


def _seed_visited(out_dir: Path, rows: list[tuple[str, str, float]]) -> None:
    with sqlite3.connect(out_dir / "frontier.db") as con:
        for url, domain, fetched_at in rows:
            con.execute(
                "INSERT INTO visited (url_hash, url, domain, status, fetched_at) "
                "VALUES (?, ?, ?, 200, ?)",
                (url[:24], url, domain, fetched_at),
            )


def _seed_nodes(out_dir: Path, rows: list[tuple[str, str, str, float]]) -> None:
    with sqlite3.connect(out_dir / "graph.db") as con:
        for kind, label, props, first_seen in rows:
            con.execute(
                "INSERT INTO nodes (kind, label, props, first_seen, last_seen) "
                "VALUES (?, ?, ?, ?, ?)",
                (kind, label, props, first_seen, first_seen),
            )


def test_today_excludes_backdated_rows(tmp_path: Path) -> None:
    stop = threading.Event()
    httpd = app.create_server(
        tmp_path / "out", tmp_path / "state", "127.0.0.1", 0, "t", stop
    )
    state = httpd.daemon_state
    try:
        _seed_visited(
            state.out_dir,
            [
                ("https://today.example/a", "today.example", HOUR_AGO),
                ("https://old.example/b", "old.example", TEN_DAYS_AGO),
            ],
        )
        _seed_nodes(
            state.out_dir,
            [
                ("email", "founder@today.example", '{"kind": "personal"}', HOUR_AGO),
                ("email", "old@old.example", '{"kind": "personal"}', TEN_DAYS_AGO),
                ("domain", "today.example", "{}", HOUR_AGO),
                ("domain", "old.example", "{}", TEN_DAYS_AGO),
            ],
        )
        block = today.today_block(state, now=NOON)

        assert block["pages"] == 1
        assert block["domains"] == 1
        assert block["new_domains"] == 1
        assert block["emails"]["personal"] == 1
        assert block["emails_total"] == 1
        assert block["uniques"] == {"pages": 1, "domains": 1, "emails": 1}
        assert block["hours"][11] == {"hour": 11, "pages": 1, "hits": 1}
        assert block["week"][-1] == {
            "date": "2026-12-20",
            "pages": 1,
            "hits": 1,
            "personal_hits": 1,
        }
        assert sum(day["pages"] for day in block["week"]) == 1
    finally:
        state.close_handles()
