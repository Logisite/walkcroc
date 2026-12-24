"""SQLite frontier: resume state, URL dedupe, domain bookkeeping.

The append-only JSONL results file is the source of truth for *emails*;
this DB is the source of truth for *what has already been crawled* so a
restarted or continuous run never redoes finished domains. WAL mode +
one connection guarded by a lock (worker threads share it safely).
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

from sqlalchemy import create_engine, delete, func, insert, select, text, update
from sqlalchemy.engine import CursorResult, Engine
from sqlalchemy.orm import Session

from walkcroc.kernel.frontier.models import Domain, FrontierBase, QueuedUrl, Visited


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8", "ignore")).hexdigest()[:24]


class Frontier:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._lock = threading.Lock()
        self._engine: Engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"timeout": 30, "check_same_thread": False},
        )
        self._init_schema()

    def _init_schema(self) -> None:
        with self._engine.connect() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA synchronous=NORMAL"))
            conn.commit()
        FrontierBase.metadata.create_all(self._engine)

    def register_domains(self, domains: Iterable[str]) -> int:
        """Insert pending domains; returns count newly added."""
        added = 0
        now = time.time()
        with self._lock, Session(self._engine) as session:
            for domain in domains:
                result = cast(
                    CursorResult[Any],
                    session.execute(
                        insert(Domain)
                        .prefix_with("OR IGNORE")
                        .values(domain=domain, status="pending", updated_at=now)
                    ),
                )
                added += int(result.rowcount or 0)
            session.commit()
        return added

    def pending_domains(self, limit: int | None = None) -> list[str]:
        stmt = (
            select(Domain.domain)
            .where(Domain.status != "done")
            .order_by(Domain.updated_at, Domain.domain)
        )
        if limit:
            stmt = stmt.limit(int(limit))
        with self._lock, Session(self._engine) as session:
            return [row[0] for row in session.execute(stmt).all()]

    def is_done(self, domain: str) -> bool:
        return self.domain_status(domain) == "done"

    def browser_queue_path(self) -> Path:
        return self.db_path.parent / "browser_queue.jsonl"

    def append_browser_queue(self, entry: dict[str, Any]) -> None:
        with self._lock, self.browser_queue_path().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
            fh.flush()

    def read_browser_queue(self) -> list[str]:
        path = self.browser_queue_path()
        return path.read_text(errors="ignore").splitlines() if path.exists() else []

    def rewrite_browser_queue(self, lines: list[str]) -> None:
        with self._lock:
            self.browser_queue_path().write_text(
                "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
            )

    def yielding_domains(self, limit: int = 30) -> list[str]:
        stmt = (
            select(Domain.domain)
            .where(
                Domain.status.in_(["done", "partial"]),
                Domain.emails_found > 0,
            )
            .order_by(Domain.emails_found.desc(), Domain.domain)
            .limit(int(limit))
        )
        with self._lock, Session(self._engine) as session:
            return [row[0] for row in session.execute(stmt).all()]

    def known_domain(self, domain: str) -> bool:
        """True when domain or any parent of it is a registered domain."""
        host = domain.lower().removeprefix("www.").rstrip("/").split(":")[0]
        parts = host.split(".")
        for cut in range(len(parts) - 1):
            if self.domain_status(".".join(parts[cut:])) is not None:
                return True
        return False

    def all_domains(self, limit: int = 100_000) -> list[str]:
        stmt = select(Domain.domain).order_by(Domain.domain).limit(int(limit))
        with self._lock, Session(self._engine) as session:
            return [str(row[0]) for row in session.execute(stmt).all()]

    def domain_status(self, domain: str) -> str | None:
        with self._lock, Session(self._engine) as session:
            row = session.execute(
                select(Domain.status).where(Domain.domain == domain)
            ).fetchone()
        return row[0] if row else None

    def finish_domain(
        self, domain: str, pages: int, emails_found: int, ok: bool
    ) -> None:
        self.finish_domain_status(
            domain, pages, emails_found, "done" if ok else "failed"
        )

    def enqueue_url(self, domain: str, url: str, priority: int, depth: int) -> bool:
        with self._lock, Session(self._engine) as session:
            result = cast(
                CursorResult[Any],
                session.execute(
                    insert(QueuedUrl)
                    .prefix_with("OR IGNORE")
                    .values(
                        domain=domain,
                        url_hash=url_hash(url),
                        url=url,
                        priority=priority,
                        depth=depth,
                    )
                ),
            )
            session.commit()
            return int(result.rowcount or 0) > 0

    def dequeue_url(self, domain: str, url: str) -> None:
        with self._lock, Session(self._engine) as session:
            session.execute(
                delete(QueuedUrl).where(
                    QueuedUrl.domain == domain,
                    QueuedUrl.url_hash == url_hash(url),
                )
            )
            session.commit()

    def queued_urls(self, domain: str) -> list[tuple[int, str, int]]:
        """All queued (priority, url, depth) rows for a domain, pop order."""
        stmt = (
            select(QueuedUrl.priority, QueuedUrl.url, QueuedUrl.depth)
            .where(QueuedUrl.domain == domain)
            .order_by(QueuedUrl.priority.desc(), QueuedUrl.id.asc())
        )
        with self._lock, Session(self._engine) as session:
            return [(int(p), str(u), int(d)) for p, u, d in session.execute(stmt).all()]

    def queue_len(self, domain: str) -> int:
        stmt = (
            select(func.count())
            .select_from(QueuedUrl)
            .where(QueuedUrl.domain == domain)
        )
        with self._lock, Session(self._engine) as session:
            return int(session.execute(stmt).scalar_one())

    def finish_domain_status(
        self, domain: str, pages: int, emails_found: int, status: str
    ) -> None:
        with self._lock, Session(self._engine) as session:
            session.execute(
                update(Domain)
                .where(Domain.domain == domain)
                .values(
                    status=status,
                    pages=pages,
                    emails_found=emails_found,
                    updated_at=time.time(),
                )
            )
            session.commit()

    def reopen_domain(self, domain: str) -> None:
        with self._lock, Session(self._engine) as session:
            session.execute(delete(Visited).where(Visited.domain == domain))
            session.execute(
                update(Domain)
                .where(Domain.domain == domain)
                .values(status="pending", updated_at=time.time())
            )
            session.commit()

    def seen(self, url: str) -> bool:
        with self._lock, Session(self._engine) as session:
            row = session.execute(
                select(Visited.url_hash).where(Visited.url_hash == url_hash(url))
            ).fetchone()
        return row is not None

    def record_page(self, url: str, domain: str, status: int | None) -> None:
        with self._lock, Session(self._engine) as session:
            session.execute(
                insert(Visited)
                .prefix_with("OR IGNORE")
                .values(
                    url_hash=url_hash(url),
                    url=url,
                    domain=domain,
                    status=status,
                    fetched_at=time.time(),
                )
            )
            session.commit()

    def probe_write(self) -> bool:
        try:
            with self._lock, self._engine.begin() as conn:
                conn.execute(text("BEGIN IMMEDIATE"))
                conn.execute(text("ROLLBACK"))
        except Exception:
            return False
        else:
            return True

    def checkpoint(self) -> None:
        for attempt in range(3):
            try:
                with self._lock, self._engine.begin() as conn:
                    conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE)"))
            except Exception:
                time.sleep(0.1 * (attempt + 1))
            else:
                return

    def stats(self) -> dict[str, Any]:
        with self._lock, Session(self._engine) as session:
            rows = session.execute(
                select(Domain.status, func.count()).group_by(Domain.status)
            ).all()
            visited = int(
                session.execute(select(func.count()).select_from(Visited)).scalar_one()
            )
        return {
            "domains_by_status": {str(k): int(v) for k, v in rows},
            "visited_urls": visited,
        }

    def visited_since(self, since: float) -> list[tuple[float, str]]:
        """Fetched page timestamps and domains at or after an epoch boundary."""
        stmt = (
            select(Visited.fetched_at, Visited.domain)
            .where(Visited.fetched_at >= since)
            .order_by(Visited.fetched_at)
        )
        with self._lock, Session(self._engine) as session:
            return [(float(t), str(d)) for t, d in session.execute(stmt).all()]

    def close(self) -> None:
        with suppress(Exception):
            self._engine.dispose()
