"""Tests for AI task extraction, mocked Gemini/Groq calls, and voice language detection."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import pytest

from jarvis.ai_service import AIService, extract_task_tag
from jarvis.voice_service import detect_tts_voice, strip_markdown_for_tts


def test_extract_task_tag() -> None:
    raw = "Albatta, xo'jayinga yetkazaman.\n\n[JARVIS_TASK: Ertaga 14:00 da uchrashuv]"
    parsed = extract_task_tag(raw)
    assert parsed.text == "Albatta, xo'jayinga yetkazaman."
    assert parsed.task_summary == "Ertaga 14:00 da uchrashuv"


def test_voice_detection_and_markdown_cleanup() -> None:
    assert detect_tts_voice("Assalomu alaykum, yaxshimisiz? O'zim yordam beraman.") == "uz-UZ-SardorNeural"
    assert detect_tts_voice("Здравствуйте, я помощник.") == "ru-RU-DmitryNeural"
    assert detect_tts_voice("Салом, ўзбекча қандайсиз?") == "uz-UZ-SardorNeural"
    assert detect_tts_voice("Hello, I will let him know shortly.") == "en-US-AndrewNeural"

    cleaned = strip_markdown_for_tts("**Salom!** `kod` va [havola](https://example.com)")
    assert cleaned == "Salom! kod va havola"


@pytest.mark.asyncio
async def test_gemini_ai_service_transcribe_and_reply(tmp_path: Path) -> None:
    audio_file = tmp_path / "sample.ogg"
    audio_file.write_bytes(b"OggS-dummy")

    class FakeGeminiModels:
        async def generate_content(self, *, model, contents, config):
            if isinstance(contents, list) and len(contents) == 2 and isinstance(contents[1], str):
                return SimpleNamespace(text="Ertaga soat uchda uchrashsak bo'ladimi?")
            return SimpleNamespace(
                text=(
                    "Assalomu alaykum! Azizbek hozir bandlar, uchrashuv so'rovingizni yozib oldim.\n"
                    "[JARVIS_TASK: Ertaga 15:00 da uchrashuv so'rovi]"
                )
            )

    fake_gemini = SimpleNamespace(aio=SimpleNamespace(models=FakeGeminiModels()))
    service = AIService(provider="gemini", gemini_api_key="test", gemini_client=fake_gemini)

    transcript = await service.transcribe_audio(audio_file)
    assert "uchrashsak" in transcript

    reply = await service.generate_reply(
        sender_name="Dilshod",
        user_message=transcript,
        history=[],
        owner_name="Azizbek",
        persona="Sen {owner_name}ning yordamchisisan.",
        is_voice=True,
    )
    assert "Azizbek" in reply.text
    assert reply.task_summary == "Ertaga 15:00 da uchrashuv so'rovi"


@pytest.mark.asyncio
async def test_groq_ai_service_transcribe_and_reply(tmp_path: Path) -> None:
    audio_file = tmp_path / "sample.ogg"
    audio_file.write_bytes(b"OggS-dummy")

    class FakeTranscriptions:
        async def create(self, **kwargs):
            assert kwargs["model"] == "whisper-large-v3-turbo"
            return "Salom, bu test."

    class FakeCompletions:
        async def create(self, **kwargs):
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="Va alaykum assalom!"))]
            )

    fake_groq = SimpleNamespace(
        audio=SimpleNamespace(transcriptions=FakeTranscriptions()),
        chat=SimpleNamespace(completions=FakeCompletions()),
    )

    service = AIService(provider="groq", groq_api_key="test", groq_client=fake_groq)
    assert await service.transcribe_audio(audio_file) == "Salom, bu test."
    reply = await service.generate_reply(
        sender_name="Dilshod",
        user_message="Salom",
        history=[],
        owner_name="Azizbek",
        persona="Sen {owner_name}ning yordamchisisan.",
    )
    assert reply.text == "Va alaykum assalom!"
