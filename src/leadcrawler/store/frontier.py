"""SQLite frontier: resume state, URL dedupe, domain bookkeeping.

The append-only JSONL results file is the source of truth for *emails*;
this DB is the source of truth for *what has already been crawled* so a
restarted or continuous run never redoes finished domains. WAL mode +
one connection guarded by a lock (worker threads share it safely).
"""
from __future__ import annotations

import hashlib
import sqlite3
import threading
import time
from pathlib import Path


def url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8", "ignore")).hexdigest()[:24]


class Frontier:
    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._init_schema()
        self._conn.commit()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS domains (
                domain TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending',   -- pending|done|failed
                pages INTEGER NOT NULL DEFAULT 0,
                emails_found INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS visited (
                url_hash TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                domain TEXT NOT NULL,
                status INTEGER,
                fetched_at REAL NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_visited_domain ON visited(domain);
            CREATE TABLE IF NOT EXISTS queued_urls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                domain TEXT NOT NULL,
                url_hash TEXT NOT NULL,
                url TEXT NOT NULL,
                priority INTEGER NOT NULL DEFAULT 0,
                depth INTEGER NOT NULL DEFAULT 0,
                UNIQUE(domain, url_hash)
            );
            CREATE INDEX IF NOT EXISTS idx_queue_domain_pri ON queued_urls(domain, priority DESC, id);
            """
        )

    # -- domains ---------------------------------------------------------
    def register_domains(self, domains) -> int:
        """Insert pending domains; returns count newly added."""
        now = time.time()
        added = 0
        with self._lock:
            for d in domains:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO domains(domain, status, updated_at) VALUES (?, 'pending', ?)",
                    (d, now),
                )
                added += cur.rowcount
            self._conn.commit()
        return added

    def pending_domains(self, limit: int | None = None) -> list[str]:
        q = "SELECT domain FROM domains WHERE status != 'done' ORDER BY updated_at, domain"
        if limit:
            q += f" LIMIT {int(limit)}"
        with self._lock:
            return [r[0] for r in self._conn.execute(q).fetchall()]

    def is_done(self, domain: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT status FROM domains WHERE domain = ?", (domain,)
            ).fetchone()
        return bool(row and row[0] == "done")

    def finish_domain(self, domain: str, pages: int, emails_found: int, ok: bool) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE domains SET status=?, pages=?, emails_found=?, updated_at=? WHERE domain=?",
                ("done" if ok else "failed", pages, emails_found, time.time(), domain),
            )
            self._conn.commit()

    # durable per-domain URL queue, priority DESC then FIFO
    def enqueue_url(self, domain: str, url: str, priority: int, depth: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO queued_urls(domain, url_hash, url, priority, depth) "
                "VALUES (?,?,?,?,?)", (domain, url_hash(url), url, priority, depth))
            self._conn.commit()
            return cur.rowcount > 0

    def dequeue_url(self, domain: str, url: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM queued_urls WHERE domain=? AND url_hash=?",
                (domain, url_hash(url)))
            self._conn.commit()

    def queued_urls(self, domain: str) -> list[tuple[int, str, int]]:
        """All queued (priority, url, depth) rows for a domain, pop order."""
        with self._lock:
            return [(p, u, d) for u, p, d in self._conn.execute(
                "SELECT url, priority, depth FROM queued_urls WHERE domain=? "
                "ORDER BY priority DESC, id ASC", (domain,)).fetchall()]

    def queue_len(self, domain: str) -> int:
        with self._lock:
            return self._conn.execute(
                "SELECT COUNT(*) FROM queued_urls WHERE domain=?", (domain,)).fetchone()[0]

    def finish_domain_status(self, domain: str, pages: int, emails_found: int, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE domains SET status=?, pages=?, emails_found=?, updated_at=? WHERE domain=?",
                (status, pages, emails_found, time.time(), domain))
            self._conn.commit()

    def reopen_domain(self, domain: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM visited WHERE domain=?", (domain,))
            self._conn.execute(
                "UPDATE domains SET status='pending', updated_at=? WHERE domain=?",
                (time.time(), domain))
            self._conn.commit()

    # -- urls ------------------------------------------------------------
    def seen(self, url: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM visited WHERE url_hash = ?", (url_hash(url),)
            ).fetchone()
        return row is not None

    def record_page(self, url: str, domain: str, status: int | None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR IGNORE INTO visited(url_hash, url, domain, status, fetched_at) VALUES (?,?,?,?,?)",
                (url_hash(url), url, domain, status, time.time()),
            )
            self._conn.commit()

    def stats(self) -> dict:
        with self._lock:
            d = self._conn.execute(
                "SELECT status, COUNT(*) FROM domains GROUP BY status"
            ).fetchall()
            v = self._conn.execute("SELECT COUNT(*) FROM visited").fetchone()[0]
        return {"domains_by_status": dict(d), "visited_urls": v}

    def close(self) -> None:
        with self._lock:
            self._conn.close()
