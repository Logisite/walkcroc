"""Today and trailing-week activity block served by watch and stats."""

from __future__ import annotations

import time
from datetime import datetime
from typing import TYPE_CHECKING, Any

from walkcroc.kernel.activity import bucket, day_labels, windows

if TYPE_CHECKING:
    from walkcroc.daemon.api.live import DaemonState

_PERSONAL = frozenset({"personal", "personal_freemail"})
_CANONICAL_KINDS = ("personal", "personal_freemail", "third_party", "generic")


def _kind_counts(kinds: list[str]) -> dict[str, int]:
    counts = dict.fromkeys(_CANONICAL_KINDS, 0)
    for kind in kinds:
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def today_block(state: DaemonState, now: float | None = None) -> dict[str, Any]:
    """Calendar-day activity from indexed frontier and graph rows."""
    moment = time.time() if now is None else now
    win = windows(moment, state.timezone)
    frontier = state.frontier
    graph = state.graph
    if frontier is None or graph is None:
        return {"timezone": str(win.tz), "available": False}

    visits = frontier.visited_since(win.week_start)
    nodes = graph.nodes_since(win.week_start)
    visit_ts = [t for t, _domain in visits]
    email_nodes = [
        (t, kind) for t, node_kind, _label, kind in nodes if node_kind == "email"
    ]
    email_ts = [t for t, _kind in email_nodes]

    today_visits = [t for t in visit_ts if t >= win.today_start]
    today_emails = [t for t in email_ts if t >= win.today_start]
    today_kinds = [kind for t, kind in email_nodes if t >= win.today_start]
    today_email_labels = {
        label
        for t, node_kind, label, _kind in nodes
        if node_kind == "email" and t >= win.today_start
    }
    today_domains = {domain for t, domain in visits if t >= win.today_start}
    new_domains = sum(
        1 for t, kind, _label, _ in nodes if kind == "domain" and t >= win.today_start
    )

    local_now = datetime.fromtimestamp(moment, win.tz)
    page_hours = bucket(today_visits, win.hour_starts)
    hit_hours = bucket(today_emails, win.hour_starts)
    page_days = bucket(visit_ts, win.week_starts)
    hit_days = bucket(email_ts, win.week_starts)
    personal_days = bucket(
        [t for t, kind in email_nodes if kind in _PERSONAL], win.week_starts
    )
    return {
        "timezone": str(win.tz),
        "day": local_now.strftime("%Y-%m-%d"),
        "pages": len(today_visits),
        "domains": len(today_domains),
        "new_domains": new_domains,
        "emails": _kind_counts(today_kinds),
        "emails_total": len(today_kinds),
        "uniques": {
            "pages": len(set(today_visits)),
            "domains": len(today_domains),
            "emails": len(today_email_labels),
        },
        "hours": [
            {"hour": h, "pages": page_hours[h], "hits": hit_hours[h]}
            for h in range(local_now.hour + 1)
        ],
        "week": [
            {
                "date": label,
                "pages": page_days[i],
                "hits": hit_days[i],
                "personal_hits": personal_days[i],
            }
            for i, label in enumerate(day_labels(win))
        ],
    }
