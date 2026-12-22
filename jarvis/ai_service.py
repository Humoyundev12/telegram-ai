"""AI service supporting Google Gemini (multimodal audio + text) and Groq (Whisper + LLM)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import mimetypes
from pathlib import Path
import re
from typing import Any, Sequence

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from groq import AsyncGroq

TASK_TAG_PATTERN = re.compile(r"\[JARVIS_TASK:\s*(.+?)\]", re.IGNORECASE | re.DOTALL)

AUDIO_MIME_FALLBACKS = {
    ".ogg": "audio/ogg",
    ".oga": "audio/ogg",
    ".opus": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".mp4": "video/mp4",
    ".webm": "audio/webm",
}


@dataclass(slots=True)
class AssistantReply:
    """Parsed assistant reply along with any extracted owner follow-up task."""

    text: str
    task_summary: str | None = None


def extract_task_tag(raw_text: str) -> AssistantReply:
    """Strip optional `[JARVIS_TASK: ...]` marker from model output cleanly."""
    matches = TASK_TAG_PATTERN.findall(raw_text)
    cleaned = TASK_TAG_PATTERN.sub("", raw_text).strip()
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    task_summary = " | ".join(m.strip() for m in matches if m.strip()) or None
    return AssistantReply(text=cleaned, task_summary=task_summary)


def detect_audio_mime_type(audio_path: Path) -> str:
    """Infer MIME type for Telegram voice notes, audio files, and video notes."""
    ext = audio_path.suffix.lower()
    if ext in AUDIO_MIME_FALLBACKS:
        return AUDIO_MIME_FALLBACKS[ext]
    guessed, _ = mimetypes.guess_type(str(audio_path))
    return guessed or "audio/ogg"


def build_system_instruction(
    sender_name: str,
    owner_name: str,
    persona: str,
    away_reason: str | None = None,
    contact_notes: str | None = None,
    is_voice: bool = False,
) -> str:
    """Build the system instruction shared by Gemini and Groq backends."""
    parts = [
        persona.format(owner_name=owner_name),
        f"Suhbatdosh ismi: {sender_name}.",
    ]
    if away_reason:
        parts.append(f"Xo'jayin hozirgi holati / sababi: {away_reason}.")
    if contact_notes:
        parts.append(f"Bu kontakt haqida eslatma: {contact_notes}.")
    if is_voice:
        parts.append(
            "Eslatma: Suhbatdosh ovozli xabar yubordi (yuqoridagi matn uning transkripsiyasi). "
            "Javobni tabiiy va ovozda o'qishga qulay, lo'nda shaklda yoz."
        )
    return "\n".join(parts)


class AIService:
    """Unified async wrapper over Google Gemini API and Groq API."""

    def __init__(
        self,
        provider: str = "gemini",
        gemini_api_key: str = "",
        gemini_model: str = "gemini-3.5-flash-lite",
        groq_api_key: str = "",
        groq_chat_model: str = "llama-3.3-70b-versatile",
        groq_stt_model: str = "whisper-large-v3-turbo",
        gemini_client: Any = None,
        groq_client: AsyncGroq | None = None,
    ) -> None:
        self.provider = provider
        self.gemini_model = gemini_model
        self.groq_chat_model = groq_chat_model
        self.groq_stt_model = groq_stt_model

        if self.provider == "gemini":
            self._gemini_client = gemini_client or genai.Client(api_key=gemini_api_key)
            self._groq_client = groq_client
        elif self.provider == "groq":
            self._gemini_client = gemini_client
            self._groq_client = groq_client or AsyncGroq(api_key=groq_api_key)
        else:
            raise ValueError(f"Unsupported AI provider: {provider!r}")

    async def _generate_gemini_with_retry(
        self,
        *,
        contents: Any,
        config: genai_types.GenerateContentConfig,
        attempts: int = 3,
    ) -> Any:
        """Call Gemini generate_content with brief retries on transient 503/429 spikes."""
        last_exc: Exception | None = None
        for attempt in range(1, attempts + 1):
            try:
                return await self._gemini_client.aio.models.generate_content(
                    model=self.gemini_model,
                    contents=contents,
                    config=config,
                )
            except genai_errors.APIError as exc:
                last_exc = exc
                status_code = getattr(exc, "code", None)
                if status_code not in {429, 500, 503, 504} or attempt == attempts:
                    raise
                await asyncio.sleep(2 * attempt)
        assert last_exc is not None
        raise last_exc

    async def transcribe_audio(self, audio_path: Path, language: str | None = None) -> str:
        """Transcribe a Telegram voice, audio, or video-note file into text."""
        if not audio_path.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")

        if self.provider == "gemini":
            audio_bytes = audio_path.read_bytes()
            mime_type = detect_audio_mime_type(audio_path)
            prompt = (
                "Ushbu audio/ovozli xabarni so'zma-so'z transkripsiya qil. "
                "Faqat eshitilgan matnni yoz, izoh yoki sarlavha qo'shma."
            )
            if language:
                prompt += f" Asosiy til: {language}."

            response = await self._generate_gemini_with_retry(
                contents=[
                    genai_types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                    prompt,
                ],
                config=genai_types.GenerateContentConfig(temperature=0.0),
            )
            return (getattr(response, "text", None) or "").strip()

        with audio_path.open("rb") as audio_file:
            kwargs: dict[str, object] = {
                "file": (audio_path.name, audio_file.read()),
                "model": self.groq_stt_model,
                "response_format": "text",
                "temperature": 0.0,
            }
            if language:
                kwargs["language"] = language
            result = await self._groq_client.audio.transcriptions.create(**kwargs)

        if isinstance(result, str):
            return result.strip()
        return str(getattr(result, "text", "")).strip()

    async def generate_reply(
        self,
        sender_name: str,
        user_message: str,
        history: Sequence[dict[str, str]],
        owner_name: str,
        persona: str,
        away_reason: str | None = None,
        contact_notes: str | None = None,
        is_voice: bool = False,
    ) -> AssistantReply:
        """Generate an intelligent assistant response acting on the owner's behalf."""
        system_instruction = build_system_instruction(
            sender_name=sender_name,
            owner_name=owner_name,
            persona=persona,
            away_reason=away_reason,
            contact_notes=contact_notes,
            is_voice=is_voice,
        )

        normalized_history: list[dict[str, str]] = []
        for turn in history:
            role = turn.get("role", "user")
            if role not in {"user", "assistant"}:
                role = "user"
            content = turn.get("content", "").strip()
            if content:
                normalized_history.append({"role": role, "content": content})

        if not normalized_history or normalized_history[-1]["content"] != user_message.strip():
            normalized_history.append({"role": "user", "content": user_message.strip()})

        if self.provider == "gemini":
            contents = [
                genai_types.Content(
                    role="model" if turn["role"] == "assistant" else "user",
                    parts=[genai_types.Part.from_text(text=turn["content"])],
                )
                for turn in normalized_history
            ]
            response = await self._generate_gemini_with_retry(
                contents=contents,
                config=genai_types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=0.6,
                    max_output_tokens=700,
                ),
            )
            raw_reply = (getattr(response, "text", None) or "").strip()
        else:
            messages = [{"role": "system", "content": system_instruction}, *normalized_history]
            response = await self._groq_client.chat.completions.create(
                model=self.groq_chat_model,
                messages=messages,
                temperature=0.6,
                max_tokens=700,
            )
            raw_reply = (response.choices[0].message.content or "").strip()

        if not raw_reply:
            raw_reply = (
                f"Assalomu alaykum! Men {owner_name}ning yordamchisiman. "
                "Xabaringizni qabul qildim, tez orada javob berishadi."
            )
        return extract_task_tag(raw_reply)
