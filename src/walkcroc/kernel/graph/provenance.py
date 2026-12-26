"""Provenance queries over graph edges via the ORM."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from walkcroc.kernel.graph.models import Edge, Node
from walkcroc.kernel.graph.store.base import StoreBase, norm_label


class Provenance(StoreBase):
    def find_on(self, email: str) -> list[dict[str, Any]]:
        """Return the pages/sources an email was found on, via `found_on`."""
        with self._lock, self._engine.connect() as conn:
            rows = conn.execute(
                select(Node.label, Edge.source, Edge.ts)
                .join(Edge, Edge.src == Node.id)
                .join(Node, Node.id == Edge.dst)
                .where(
                    Node.kind == "email",
                    Node.label == norm_label("email", email),
                    Edge.rel == "found_on",
                )
                .order_by(Edge.ts.desc())
            ).all()
        return [
            {"source": str(source or ""), "label": str(label), "ts": float(ts or 0)}
            for label, source, ts in rows
        ]

    def seed_origin(self, domain: str) -> list[dict[str, Any]]:
        """Return discovery provenance edges for a domain."""
        with self._lock, self._engine.connect() as conn:
            rows = conn.execute(
                select(Node.kind, Node.label, Edge.rel, Edge.source, Edge.ts)
                .join(Node, Node.id == Edge.src)
                .join(Edge, Edge.src == Node.id)
                .where(
                    Node.kind == "domain",
                    Node.label == norm_label("domain", domain),
                    Edge.rel.in_(["discovered_via", "links_to"]),
                )
                .order_by(Edge.ts.desc())
            ).all()
        return [
            {
                "via": str(via),
                "rel": str(rel),
                "source": str(source or ""),
                "ts": float(ts or 0),
            }
            for via, rel, source, ts in rows
        ]
