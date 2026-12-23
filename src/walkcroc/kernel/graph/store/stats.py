"""Graph aggregates: kind distribution, counts, recent nodes."""

from __future__ import annotations

import json
import logging
from contextlib import suppress
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from walkcroc.kernel.graph.models import Edge, Node
from walkcroc.kernel.graph.store.base import StoreBase

log = logging.getLogger(__name__)


class Stats(StoreBase):
    def stats(self) -> dict[str, Any]:
        with self._lock, Session(self._engine) as session:
            nodes = session.execute(
                select(Node.kind, func.count()).group_by(Node.kind)
            ).all()
            edges = int(
                session.execute(select(func.count()).select_from(Edge)).scalar_one()
            )
        return {
            "nodes_by_kind": dict(nodes),
            "edges": edges,
            "email_kinds": self.kind_distribution(),
        }

    def kind_distribution(self) -> dict[str, int]:
        try:
            return self._duck().kind_distribution()
        except Exception:
            log.debug(
                "duckdb read unavailable; falling back to sqlalchemy",
                exc_info=True,
            )
        with self._lock, Session(self._engine) as session:
            rows = session.execute(select(Node.props).where(Node.kind == "email")).all()
        dist: dict[str, int] = {}
        for (props_json,) in rows:
            bucket = "unclassified"
            parsed: object = None
            with suppress(Exception):
                parsed = json.loads(props_json or "{}")
            if isinstance(parsed, dict):
                raw = cast(dict[str, Any], parsed).get("kind")
                if isinstance(raw, str) and raw:
                    bucket = raw
            dist[bucket] = dist.get(bucket, 0) + 1
        return dist

    def nodes_since(self, since: float) -> list[tuple[float, str, str, str]]:
        """Node first-seen timestamps with kind, label and email kind."""
        stmt = (
            select(Node.first_seen, Node.kind, Node.label, Node.props)
            .where(Node.first_seen >= since)
            .order_by(Node.first_seen)
        )
        with self._lock, Session(self._engine) as session:
            rows = session.execute(stmt).all()
        out: list[tuple[float, str, str, str]] = []
        for first_seen, kind, label, props in rows:
            email_kind = ""
            if str(kind) == "email":
                parsed: object = None
                with suppress(Exception):
                    parsed = json.loads(props or "{}")
                if isinstance(parsed, dict):
                    raw = cast(dict[str, Any], parsed).get("kind")
                    email_kind = str(raw) if raw else "unclassified"
            out.append((float(first_seen), str(kind), str(label), email_kind))
        return out
