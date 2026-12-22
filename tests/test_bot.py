"""Tests for JarvisBot owner commands and incoming text/voice message routing."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import pytest

from jarvis.ai_service import AssistantReply
from jarvis.bot import JarvisBot
from jarvis.config import Settings
from jarvis.database import Database


class DummyAction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class FakeTelegramClient:
    def __init__(self) -> None:
        self.sent_messages: list[tuple[object, str]] = []
        self.sent_files: list[dict[str, object]] = []

    def action(self, chat_id: int, action_name: str) -> DummyAction:
        return DummyAction()

    async def send_message(self, target, text: str) -> None:
        self.sent_messages.append((target, text))

    async def send_file(self, target, **kwargs) -> None:
        self.sent_files.append({"target": target, **kwargs})


class FakeAI:
    async def transcribe_audio(self, audio_path: Path, language: str | None = None) -> str:
        assert audio_path.exists()
        return "Salom, ertaga uchrashamizmi?"

    async def generate_reply(self, **kwargs) -> AssistantReply:
        return AssistantReply(
            text="Va alaykum assalom! Xo'jayinga xabaringizni yetkazaman.",
            task_summary="Ertaga uchrashuv haqida so'radi",
        )


class FakeVoice:
    def __init__(self, temp_dir: Path) -> None:
        self.temp_dir = temp_dir

    async def synthesize_voice_note(self, text: str) -> tuple[Path, bool]:
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        out = self.temp_dir / "reply.ogg"
        out.write_bytes(b"OggS-reply")
        return out, True


class FakeEvent:
    def __init__(
        self,
        chat_id: int,
        raw_text: str = "",
        is_private: bool = True,
        out: bool = False,
        has_voice: bool = False,
        temp_source: Path | None = None,
    ) -> None:
        self.chat_id = chat_id
        self.raw_text = raw_text
        self.is_private = is_private
        self.is_group = not is_private
        self.out = out
        self.replies: list[str] = []
        self._temp_source = temp_source

        async def _download_media(file: str) -> str:
            target = Path(f"{file}.oga")
            target.write_bytes(b"OggS-in")
            return str(target)

        self.message = SimpleNamespace(
            id=42,
            action=None,
            voice=SimpleNamespace(duration=3) if has_voice else None,
            audio=None,
            video_note=None,
            mentioned=False,
            is_reply=False,
            download_media=_download_media,
        )

    async def get_sender(self):
        return SimpleNamespace(first_name="Jasur", last_name="Karimov", username="jasur", bot=False)

    async def reply(self, text: str) -> None:
        self.replies.append(text)


@pytest.mark.asyncio
async def test_owner_commands_and_voice_flow(tmp_path: Path) -> None:
    settings = Settings(
        api_id=12345,
        api_hash="hash",
        groq_api_key="key",
        owner_name="Azizbek",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "jarvis.db",
        session_path=tmp_path / "data" / "session",
        temp_dir=tmp_path / "data" / "tmp",
    )
    settings.ensure_directories()

    async with Database(settings.db_path) as db:
        fake_client = FakeTelegramClient()
        bot = JarvisBot(
            settings=settings,
            db=db,
            ai=FakeAI(),  # type: ignore[arg-type]
            voice=FakeVoice(settings.temp_dir),  # type: ignore[arg-type]
            client=fake_client,  # type: ignore[arg-type]
        )
        bot.me_id = 999999

        # Owner commands
        assert "yoqildi" in await bot.handle_owner_command("!jarvis on")
        assert "Majlisdaman" in await bot.handle_owner_command("!jarvis away Majlisdaman")
        assert "Jarvis holati" in await bot.handle_owner_command("!jarvis status")

        # Incoming voice message should transcribe, reply with voice note, notify owner, and clean temp files
        voice_event = FakeEvent(chat_id=555111, has_voice=True)
        await bot._on_new_message(voice_event)  # type: ignore[arg-type]

        assert len(fake_client.sent_files) == 1
        assert fake_client.sent_files[0]["voice_note"] is True
        assert "yetkazaman" in str(fake_client.sent_files[0]["caption"])
        assert len(fake_client.sent_messages) == 1
        assert fake_client.sent_messages[0][0] == "me"

        # Temporary media files must be deleted to save space
        assert list(settings.temp_dir.iterdir()) == []

        # Incoming text message should reply with text in mirror mode
        text_event = FakeEvent(chat_id=555222, raw_text="Salom, qachon bo'sh bo'lasiz?")
        await bot._on_new_message(text_event)  # type: ignore[arg-type]
        assert len(text_event.replies) == 1
        assert "yetkazaman" in text_event.replies[0]
