"""Write-side graph deposits: node upsert, edges, email-kind backfill."""

from __future__ import annotations

import json
import time
from contextlib import suppress
from typing import Any, cast

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

from walkcroc.kernel.graph.kinds import classify_email
from walkcroc.kernel.graph.models import Edge, Node
from walkcroc.kernel.graph.store.base import StoreBase, norm_label


class Deposits(StoreBase):
    @staticmethod
    def _with_email_kind(
        kind: str, label: str, props: dict[str, Any]
    ) -> dict[str, Any]:
        if kind == "email" and not props.get("kind"):
            props = {**props, "kind": classify_email(label, set())}
        return props

    def upsert_node(
        self, kind: str, label: str, props: dict[str, Any] | None = None
    ) -> int:
        lab = norm_label(kind, label)
        now = time.time()
        with self._lock, Session(self._engine) as session:
            node = (
                session.execute(
                    select(Node).where(Node.kind == kind, Node.label == lab)
                )
                .scalars()
                .first()
            )
            if node is None:
                node = Node(
                    kind=kind,
                    label=lab,
                    props=json.dumps(
                        self._with_email_kind(kind, lab, dict(props or {}))
                    ),
                    first_seen=now,
                    last_seen=now,
                )
                session.add(node)
                session.flush()
                node_id = int(node.id)
            else:
                merged: dict[str, Any] = self._with_email_kind(
                    kind,
                    lab,
                    {
                        **json.loads(node.props or "{}"),
                        **(props or {}),
                    },
                )
                node.props = json.dumps(merged)
                node.last_seen = now
                node_id = int(node.id)
            session.commit()
            return node_id

    def add_edge(
        self,
        src_kind: str,
        src_label: str,
        rel: str,
        dst_kind: str,
        dst_label: str,
        source: str = "",
        src_props: dict[str, Any] | None = None,
        dst_props: dict[str, Any] | None = None,
    ) -> tuple[int, int]:
        s = self.upsert_node(src_kind, src_label, src_props)
        d = self.upsert_node(dst_kind, dst_label, dst_props)
        with self._lock, Session(self._engine) as session:
            session.execute(
                insert(Edge)
                .prefix_with("OR IGNORE")
                .values(src=s, dst=d, rel=rel, source=source, ts=time.time())
            )
            session.commit()
        return s, d

    def backfill_email_kinds(self, seed_domains: set[str]) -> int:
        """Stamp/refresh kind on every email node; returns changed count.

        Non-destructive complement to the reorg sweep: rows are never
        deleted here, only reclassified against the given seed set.
        """
        seeds = {s.lower().removeprefix("www.").rstrip("/") for s in seed_domains}
        changed = 0
        with self._lock, Session(self._engine) as session:
            rows = (
                session.execute(select(Node).where(Node.kind == "email"))
                .scalars()
                .all()
            )
            for node in rows:
                parsed: object = None
                with suppress(Exception):
                    parsed = json.loads(node.props or "{}")
                props: dict[str, Any] = (
                    dict(cast(dict[str, Any], parsed))
                    if isinstance(parsed, dict)
                    else {}
                )
                new_kind = classify_email(str(node.label), seeds)
                if props.get("kind") != new_kind:
                    props["kind"] = new_kind
                    node.props = json.dumps(props)
                    changed += 1
            session.commit()
        return changed
