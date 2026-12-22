"""Tests for SQLite Database persistence, history pruning, and tasks."""

from __future__ import annotations

from pathlib import Path
import pytest
from jarvis.database import Database


@pytest.mark.asyncio
async def test_database_pruning_and_tasks(tmp_path: Path) -> None:
    db_file = tmp_path / "jarvis.db"
    async with Database(db_file, max_history_per_chat=3) as db:
        await db.upsert_chat(1001, full_name="Ali Valiyev", username="ali")
        for idx in range(5):
            role = "user" if idx % 2 == 0 else "assistant"
            await db.add_message(1001, role=role, content=f"xabar-{idx}")

        history = await db.get_recent_history(1001)
        assert [item["content"] for item in history] == ["xabar-2", "xabar-3", "xabar-4"]

        await db.set_chat_override(1001, "off")
        await db.set_chat_notes(1001, "Hamkor")
        chat = await db.get_chat(1001)
        assert chat is not None
        assert chat.auto_reply_override == "off"
        assert chat.notes == "Hamkor"

        task_id = await db.create_task(1001, "Ali Valiyev", "Ertaga soat 10:00 da qo'ng'iroq")
        pending = await db.list_tasks("pending")
        assert len(pending) == 1
        assert pending[0].id == task_id

        assert await db.complete_task(task_id) is True
        assert await db.list_tasks("pending") == []

        await db.vacuum()
        stats = await db.get_stats()
        assert stats.chats_count == 1
        assert stats.messages_count == 3
        assert stats.pending_tasks_count == 0
        assert stats.db_size_bytes > 0


@pytest.mark.asyncio
async def test_session_lease_exclusivity(tmp_path: Path) -> None:
    db_file = tmp_path / "lease.db"
    async with Database(db_file) as db:
        assert await db.try_acquire_session_lease("inst-a", ttl_seconds=30) is True
        assert await db.try_acquire_session_lease("inst-b", ttl_seconds=30) is False
        await db.release_session_lease("inst-a")
        assert await db.try_acquire_session_lease("inst-b", ttl_seconds=30) is True
