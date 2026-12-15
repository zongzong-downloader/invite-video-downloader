"""SQLite repository adapters. All SQL is isolated in this module."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .domain import ExportKind, ExportRequest, JobRecord, TokenRecord, TokenStatus


class Database:
    def __init__(self, db_path: Path):
        self._db_path = db_path
        self._guard = threading.Lock()
        self._initialize()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _initialize(self) -> None:
        with self._guard, self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tokens(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  label TEXT NOT NULL,
                  claimed_name TEXT,
                  token_hash TEXT NOT NULL UNIQUE,
                  status TEXT NOT NULL DEFAULT 'unused',
                  created_at TEXT NOT NULL,
                  first_used_at TEXT,
                  approved_at TEXT,
                  last_used_at TEXT,
                  download_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS jobs(
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  token_id INTEGER NOT NULL,
                  url TEXT NOT NULL,
                  kind TEXT NOT NULL,
                  format TEXT NOT NULL,
                  status TEXT NOT NULL,
                  filename TEXT,
                  filepath TEXT,
                  error TEXT,
                  created_at TEXT NOT NULL,
                  subtitle_lang TEXT NOT NULL DEFAULT ''
                );
                """
            )
            cols = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
            if "subtitle_lang" not in cols:
                conn.execute(
                    "ALTER TABLE jobs ADD COLUMN subtitle_lang TEXT NOT NULL DEFAULT ''"
                )


def _token_from_row(row: sqlite3.Row) -> TokenRecord:
    return TokenRecord(
        id=row["id"],
        label=row["label"],
        claimed_name=row["claimed_name"],
        token_hash=row["token_hash"],
        status=TokenStatus(row["status"]),
        created_at=row["created_at"],
        first_used_at=row["first_used_at"],
        approved_at=row["approved_at"],
        last_used_at=row["last_used_at"],
        download_count=row["download_count"],
    )


class SqliteTokenRepository:
    def __init__(self, database: Database):
        self._db = database

    def create(self, label: str, token_hash: str, created_at: str) -> TokenRecord:
        with self._db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO tokens(label, token_hash, created_at) VALUES(?,?,?)",
                (label, token_hash, created_at),
            )
            token_id = cur.lastrowid
        record = self.get_by_hash(token_hash)
        assert record is not None and record.id == token_id
        return record

    def get_by_hash(self, token_hash: str) -> TokenRecord | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM tokens WHERE token_hash=?", (token_hash,)
            ).fetchone()
        return _token_from_row(row) if row else None

    def list_all(self) -> list[TokenRecord]:
        with self._db.connect() as conn:
            rows = conn.execute("SELECT * FROM tokens ORDER BY id").fetchall()
        return [_token_from_row(row) for row in rows]

    def seed(self, label: str, token_hash: str, status: TokenStatus, now: str) -> None:
        """Seed from environment without accidentally downgrading approval.

        Precedence is revoked > approved > pending/unused. This lets approval
        be applied by moving a hash from PENDING_TOKEN_HASHES to
        APPROVED_TOKEN_HASHES on hosts with ephemeral disks.
        """
        existing = self.get_by_hash(token_hash)
        if existing is None:
            with self._db.connect() as conn:
                conn.execute(
                    "INSERT INTO tokens(label, token_hash, status, created_at, "
                    "approved_at) VALUES(?,?,?,?,?)",
                    (
                        label,
                        token_hash,
                        status.value,
                        now,
                        now if status == TokenStatus.APPROVED else None,
                    ),
                )
            return
        precedence = {
            TokenStatus.UNUSED: 0,
            TokenStatus.PENDING: 1,
            TokenStatus.APPROVED: 2,
            TokenStatus.REVOKED: 3,
        }
        if precedence[status] > precedence[existing.status]:
            self.set_status(existing.id, status, now)

    def mark_pending(self, token_id: int, claimed_name: str, now: str) -> bool:
        """Transition unused -> pending. Returns True only for that transition."""
        with self._db.connect() as conn:
            cur = conn.execute(
                "UPDATE tokens SET status='pending', claimed_name=?, "
                "first_used_at=COALESCE(first_used_at,?) "
                "WHERE id=? AND status='unused'",
                (claimed_name, now, token_id),
            )
            transitioned = cur.rowcount == 1
            if not transitioned:
                conn.execute(
                    "UPDATE tokens SET claimed_name=?, "
                    "first_used_at=COALESCE(first_used_at,?) "
                    "WHERE id=? AND status='pending'",
                    (claimed_name, now, token_id),
                )
        return transitioned

    def set_status(self, token_id: int, status: TokenStatus, now: str) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE tokens SET status=?, approved_at=? WHERE id=?",
                (status.value, now if status == TokenStatus.APPROVED else None, token_id),
            )

    def record_download(self, token_id: int, now: str) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE tokens SET download_count=download_count+1, "
                "last_used_at=? WHERE id=?",
                (now, token_id),
            )


class SqliteJobRepository:
    def __init__(self, database: Database):
        self._db = database

    def create(
        self, token_id: int, request: ExportRequest, now: str, queued: bool = False
    ) -> JobRecord:
        with self._db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO jobs(token_id,url,kind,format,status,created_at,subtitle_lang) "
                "VALUES(?,?,?,?,?,?,?)",
                (
                    token_id,
                    request.url,
                    request.kind.value,
                    request.format,
                    "queued" if queued else "running",
                    now,
                    request.subtitle_lang,
                ),
            )
            job_id = cur.lastrowid
        job = self.get(job_id)
        assert job is not None
        return job

    def get(self, job_id: int) -> JobRecord | None:
        with self._db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        return JobRecord(
            id=row["id"],
            token_id=row["token_id"],
            url=row["url"],
            kind=ExportKind(row["kind"]),
            format=row["format"],
            status=row["status"],
            filename=row["filename"],
            filepath=row["filepath"],
            error=row["error"],
            created_at=row["created_at"],
            subtitle_lang=row["subtitle_lang"] if "subtitle_lang" in row.keys() else "",
        )

    def complete(self, job_id: int, filename: str, filepath: Path) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='done', filename=?, filepath=? WHERE id=?",
                (filename, str(filepath), job_id),
            )

    def fail(self, job_id: int, error: str) -> None:
        with self._db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='failed', error=? WHERE id=?",
                (error[-800:], job_id),
            )


    def claim_next_queued(self) -> JobRecord | None:
        with self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1"
            ).fetchone()
            if not row:
                return None
            cur = conn.execute(
                "UPDATE jobs SET status='running' WHERE id=? AND status='queued'",
                (row["id"],),
            )
            if cur.rowcount != 1:
                return None
            job_id = row["id"]
        return self.get(job_id)
