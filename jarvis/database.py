"""Async database persistence supporting both PostgreSQL (Neon) and SQLite."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any
import aiosqlite
import psycopg
from psycopg.rows import dict_row


def _utc_now_iso() -> str:
    """Return current UTC timestamp in compact ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(slots=True)
class ChatRecord:
    """Stored metadata and per-chat rules for a Telegram conversation."""

    chat_id: int
    username: str | None
    full_name: str
    chat_type: str
    auto_reply_override: str | None
    notes: str | None
    last_interaction_at: str


@dataclass(slots=True)
class TaskRecord:
    """Pending or completed task captured for the account owner."""

    id: int
    chat_id: int
    requester_name: str
    summary: str
    status: str
    created_at: str


@dataclass(slots=True)
class DatabaseStats:
    """Compact summary of database footprint and stored records."""

    db_size_bytes: int
    chats_count: int
    messages_count: int
    pending_tasks_count: int
    backend: str = "sqlite"


SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chats (
    chat_id INTEGER PRIMARY KEY,
    username TEXT,
    full_name TEXT NOT NULL,
    chat_type TEXT NOT NULL DEFAULT 'private',
    auto_reply_override TEXT,
    notes TEXT,
    last_interaction_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    msg_type TEXT NOT NULL DEFAULT 'text',
    created_at TEXT NOT NULL,
    FOREIGN KEY (chat_id) REFERENCES chats(chat_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_chat_id_id
    ON messages(chat_id, id DESC);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    requester_name TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status
    ON tasks(status, id DESC);
"""

POSTGRES_SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS chats (
        chat_id BIGINT PRIMARY KEY,
        username TEXT,
        full_name TEXT NOT NULL,
        chat_type TEXT NOT NULL DEFAULT 'private',
        auto_reply_override TEXT,
        notes TEXT,
        last_interaction_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS messages (
        id BIGSERIAL PRIMARY KEY,
        chat_id BIGINT NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        msg_type TEXT NOT NULL DEFAULT 'text',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_messages_chat_id_id
        ON messages(chat_id, id DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id BIGSERIAL PRIMARY KEY,
        chat_id BIGINT NOT NULL,
        requester_name TEXT NOT NULL,
        summary TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_tasks_status
        ON tasks(status, id DESC)
    """,
]


class Database:
    """Unified async persistence layer for Neon PostgreSQL or local SQLite."""

    def __init__(
        self,
        db_path: str | Path = "data/jarvis.db",
        max_history_per_chat: int = 20,
        database_url: str = "",
    ) -> None:
        self.db_path = Path(db_path)
        self.database_url = database_url.strip()
        self.max_history_per_chat = max(2, max_history_per_chat)
        self._sqlite_conn: aiosqlite.Connection | None = None
        self._pg_conn: psycopg.AsyncConnection | None = None

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith(("postgres://", "postgresql://"))

    async def __aenter__(self) -> "Database":
        await self.connect()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()

    async def _connect_pg_with_retry(self, attempts: int = 4) -> psycopg.AsyncConnection:
        """Connect to PostgreSQL with brief retries for transient DNS/network blips."""
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                return await psycopg.AsyncConnection.connect(
                    self.database_url,
                    row_factory=dict_row,
                )
            except psycopg.OperationalError as exc:
                last_exc = exc
                if attempt < attempts:
                    await asyncio.sleep(2 * attempt)
        assert last_exc is not None
        raise last_exc

    async def connect(self) -> None:
        """Open connection to Neon PostgreSQL or SQLite and ensure schema exists."""
        if self.is_postgres:
            self._pg_conn = await self._connect_pg_with_retry()
            async with self._pg_conn.cursor() as cur:
                for stmt in POSTGRES_SCHEMA_STATEMENTS:
                    await cur.execute(stmt)
            await self._pg_conn.commit()
            return

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._sqlite_conn = await aiosqlite.connect(self.db_path)
        self._sqlite_conn.row_factory = aiosqlite.Row
        await self._sqlite_conn.execute("PRAGMA auto_vacuum = INCREMENTAL;")
        await self._sqlite_conn.execute("PRAGMA journal_mode = WAL;")
        await self._sqlite_conn.execute("PRAGMA synchronous = NORMAL;")
        await self._sqlite_conn.execute("PRAGMA foreign_keys = ON;")
        await self._sqlite_conn.executescript(SQLITE_SCHEMA)
        await self._sqlite_conn.commit()

    async def close(self) -> None:
        """Close the active database connection safely."""
        if self._pg_conn is not None:
            await self._pg_conn.close()
            self._pg_conn = None
        if self._sqlite_conn is not None:
            await self._sqlite_conn.close()
            self._sqlite_conn = None

    def _adapt_sql(self, query: str) -> str:
        """Convert SQLite `?` placeholders to PostgreSQL `%s` when needed."""
        return query.replace("?", "%s") if self.is_postgres else query

    async def _reset_pg_conn(self) -> None:
        """Close and clear a stale PostgreSQL connection."""
        if self._pg_conn is not None:
            try:
                await self._pg_conn.close()
            except Exception:
                pass
            self._pg_conn = None

    async def _ensure_pg_alive(self) -> psycopg.AsyncConnection:
        """Reconnect transparently if Neon closed an idle serverless connection."""
        if self._pg_conn is None or self._pg_conn.closed:
            self._pg_conn = await self._connect_pg_with_retry()
        return self._pg_conn

    async def _run_pg(self, operation: Any) -> Any:
        """Execute a PostgreSQL operation, transparently recovering from closed idle connections."""
        for attempt in range(2):
            conn = await self._ensure_pg_alive()
            try:
                return await operation(conn)
            except (psycopg.OperationalError, psycopg.InterfaceError):
                await self._reset_pg_conn()
                if attempt == 1:
                    raise

    async def _fetchone(self, query: str, params: tuple[Any, ...] = ()) -> Any:
        sql = self._adapt_sql(query)
        if self.is_postgres:
            async def _op(conn: psycopg.AsyncConnection) -> Any:
                async with conn.cursor() as cur:
                    await cur.execute(sql, params)
                    return await cur.fetchone()

            return await self._run_pg(_op)
        if self._sqlite_conn is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        async with self._sqlite_conn.execute(sql, params) as cur:
            return await cur.fetchone()

    async def _fetchall(self, query: str, params: tuple[Any, ...] = ()) -> list[Any]:
        sql = self._adapt_sql(query)
        if self.is_postgres:
            async def _op(conn: psycopg.AsyncConnection) -> list[Any]:
                async with conn.cursor() as cur:
                    await cur.execute(sql, params)
                    return list(await cur.fetchall())

            return await self._run_pg(_op)
        if self._sqlite_conn is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        async with self._sqlite_conn.execute(sql, params) as cur:
            return list(await cur.fetchall())

    async def _execute(
        self,
        query: str,
        params: tuple[Any, ...] = (),
        *,
        commit: bool = True,
    ) -> int:
        sql = self._adapt_sql(query)
        if self.is_postgres:
            async def _op(conn: psycopg.AsyncConnection) -> int:
                async with conn.cursor() as cur:
                    await cur.execute(sql, params)
                    affected = cur.rowcount or 0
                if commit:
                    await conn.commit()
                return affected

            return await self._run_pg(_op)
        if self._sqlite_conn is None:
            raise RuntimeError("Database is not connected. Call connect() first.")
        cursor = await self._sqlite_conn.execute(sql, params)
        if commit:
            await self._sqlite_conn.commit()
        return cursor.rowcount if cursor.rowcount and cursor.rowcount > 0 else 0

    async def get_setting(self, key: str, default: str | None = None) -> str | None:
        """Fetch a persisted runtime setting."""
        row = await self._fetchone("SELECT value FROM settings WHERE key = ?", (key,))
        return str(row["value"]) if row is not None else default

    async def set_setting(self, key: str, value: str) -> None:
        """Persist or update a runtime setting."""
        await self._execute(
            """
            INSERT INTO settings (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, _utc_now_iso()),
        )

    async def upsert_chat(
        self,
        chat_id: int,
        full_name: str,
        username: str | None = None,
        chat_type: str = "private",
    ) -> None:
        """Insert or refresh chat metadata without overwriting custom overrides or notes."""
        await self._execute(
            """
            INSERT INTO chats (chat_id, username, full_name, chat_type, last_interaction_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name,
                chat_type = excluded.chat_type,
                last_interaction_at = excluded.last_interaction_at
            """,
            (chat_id, username, full_name, chat_type, _utc_now_iso()),
        )

    async def get_chat(self, chat_id: int) -> ChatRecord | None:
        """Retrieve chat record by Telegram chat ID."""
        row = await self._fetchone(
            """
            SELECT chat_id, username, full_name, chat_type,
                   auto_reply_override, notes, last_interaction_at
            FROM chats
            WHERE chat_id = ?
            """,
            (chat_id,),
        )
        if row is None:
            return None
        return ChatRecord(
            chat_id=int(row["chat_id"]),
            username=row["username"],
            full_name=row["full_name"],
            chat_type=row["chat_type"],
            auto_reply_override=row["auto_reply_override"],
            notes=row["notes"],
            last_interaction_at=row["last_interaction_at"],
        )

    async def set_chat_override(self, chat_id: int, override: str | None) -> None:
        """Set per-chat auto-reply override ('on', 'off', or None to inherit)."""
        if override not in (None, "on", "off"):
            raise ValueError(f"Unsupported chat override: {override!r}")

        await self._execute(
            """
            INSERT INTO chats (chat_id, username, full_name, chat_type, auto_reply_override, last_interaction_at)
            VALUES (?, NULL, ?, 'private', ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                auto_reply_override = excluded.auto_reply_override
            """,
            (chat_id, f"Chat {chat_id}", override, _utc_now_iso()),
        )

    async def set_chat_notes(self, chat_id: int, notes: str | None) -> None:
        """Attach owner notes to a contact/chat so Jarvis has personalized context."""
        await self._execute(
            """
            INSERT INTO chats (chat_id, username, full_name, chat_type, notes, last_interaction_at)
            VALUES (?, NULL, ?, 'private', ?, ?)
            ON CONFLICT(chat_id) DO UPDATE SET
                notes = excluded.notes
            """,
            (chat_id, f"Chat {chat_id}", notes, _utc_now_iso()),
        )

    async def add_message(
        self,
        chat_id: int,
        role: str,
        content: str,
        msg_type: str = "text",
    ) -> None:
        """Store a message or voice transcript and prune older turns for that chat."""
        clean_content = content.strip()
        if not clean_content:
            return

        await self._execute(
            """
            INSERT INTO messages (chat_id, role, content, msg_type, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (chat_id, role, clean_content, msg_type, _utc_now_iso()),
            commit=False,
        )
        await self._execute(
            """
            DELETE FROM messages
            WHERE chat_id = ?
              AND id NOT IN (
                  SELECT id FROM messages
                  WHERE chat_id = ?
                  ORDER BY id DESC
                  LIMIT ?
              )
            """,
            (chat_id, chat_id, self.max_history_per_chat),
            commit=True,
        )

    async def get_recent_history(
        self,
        chat_id: int,
        limit: int | None = None,
    ) -> list[dict[str, str]]:
        """Return recent messages for a chat ordered chronologically."""
        effective_limit = limit if limit is not None else self.max_history_per_chat
        rows = await self._fetchall(
            """
            SELECT role, content
            FROM messages
            WHERE chat_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (chat_id, effective_limit),
        )
        return [
            {"role": row["role"], "content": row["content"]}
            for row in reversed(rows)
        ]

    async def prune_all_histories(self, keep_per_chat: int | None = None) -> int:
        """Prune old messages across all chats and return number of deleted rows."""
        limit = max(1, keep_per_chat or self.max_history_per_chat)
        return await self._execute(
            """
            DELETE FROM messages
            WHERE id IN (
                SELECT id FROM (
                    SELECT id,
                           ROW_NUMBER() OVER (PARTITION BY chat_id ORDER BY id DESC) AS rn
                    FROM messages
                ) AS ranked
                WHERE rn > ?
            )
            """,
            (limit,),
        )

    async def create_task(self, chat_id: int, requester_name: str, summary: str) -> int:
        """Save a follow-up task or request for the account owner."""
        now = _utc_now_iso()
        if self.is_postgres:
            async def _op(conn: psycopg.AsyncConnection) -> int:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        INSERT INTO tasks (chat_id, requester_name, summary, status, created_at)
                        VALUES (%s, %s, %s, 'pending', %s)
                        RETURNING id
                        """,
                        (chat_id, requester_name, summary.strip(), now),
                    )
                    row = await cur.fetchone()
                await conn.commit()
                return int(row["id"])

            return await self._run_pg(_op)

        if self._sqlite_conn is None:
            raise RuntimeError("Database is not connected.")
        cursor = await self._sqlite_conn.execute(
            """
            INSERT INTO tasks (chat_id, requester_name, summary, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
            """,
            (chat_id, requester_name, summary.strip(), now),
        )
        await self._sqlite_conn.commit()
        return int(cursor.lastrowid)

    async def list_tasks(self, status: str = "pending", limit: int = 20) -> list[TaskRecord]:
        """List tasks filtered by status."""
        rows = await self._fetchall(
            """
            SELECT id, chat_id, requester_name, summary, status, created_at
            FROM tasks
            WHERE status = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (status, limit),
        )
        return [
            TaskRecord(
                id=int(row["id"]),
                chat_id=int(row["chat_id"]),
                requester_name=row["requester_name"],
                summary=row["summary"],
                status=row["status"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    async def complete_task(self, task_id: int) -> bool:
        """Mark a pending task as done. Returns True if a row was updated."""
        affected = await self._execute(
            "UPDATE tasks SET status = 'done' WHERE id = ? AND status = 'pending'",
            (task_id,),
        )
        return affected > 0

    async def try_acquire_session_lease(
        self,
        owner_id: str,
        ttl_seconds: int = 30,
    ) -> bool:
        """Claim exclusive Telegram session lease so two instances never overlap."""
        now = int(time.time())
        new_val = f"{owner_id}|{now + ttl_seconds}"
        current = await self.get_setting("telegram_session_lease", "")
        if current and "|" in current:
            holder, exp_raw = current.split("|", 1)
            if holder != owner_id and exp_raw.isdigit() and int(exp_raw) > now:
                return False

        await self.set_setting("telegram_session_lease", new_val)
        confirmed = await self.get_setting("telegram_session_lease", "")
        return confirmed.startswith(f"{owner_id}|")

    async def release_session_lease(self, owner_id: str) -> None:
        """Release the Telegram session lease if currently held by `owner_id`."""
        current = await self.get_setting("telegram_session_lease", "")
        if current and current.startswith(f"{owner_id}|"):
            await self.set_setting("telegram_session_lease", "")

    async def vacuum(self) -> None:
        """Reclaim unused storage space on SQLite or refresh planner stats on PostgreSQL."""
        if self.is_postgres:
            await self._execute("ANALYZE;")
            return
        await self._execute("PRAGMA wal_checkpoint(TRUNCATE);", commit=False)
        await self._execute("PRAGMA incremental_vacuum;")

    async def get_stats(self) -> DatabaseStats:
        """Return database footprint and table counts."""
        chats_count = int((await self._fetchone("SELECT COUNT(*) AS cnt FROM chats"))["cnt"])
        messages_count = int((await self._fetchone("SELECT COUNT(*) AS cnt FROM messages"))["cnt"])
        pending_tasks_count = int(
            (await self._fetchone("SELECT COUNT(*) AS cnt FROM tasks WHERE status = 'pending'"))["cnt"]
        )

        if self.is_postgres:
            row = await self._fetchone("SELECT pg_database_size(current_database()) AS sz")
            db_size = int(row["sz"]) if row else 0
            return DatabaseStats(
                db_size_bytes=db_size,
                chats_count=chats_count,
                messages_count=messages_count,
                pending_tasks_count=pending_tasks_count,
                backend="postgresql",
            )

        db_size = self.db_path.stat().st_size if self.db_path.exists() else 0
        wal_path = Path(f"{self.db_path}-wal")
        if wal_path.exists():
            db_size += wal_path.stat().st_size

        return DatabaseStats(
            db_size_bytes=db_size,
            chats_count=chats_count,
            messages_count=messages_count,
            pending_tasks_count=pending_tasks_count,
            backend="sqlite",
        )
