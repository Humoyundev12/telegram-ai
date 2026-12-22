"""Text-to-speech synthesis and OGG/Opus voice-note packaging using Edge-TTS."""

from __future__ import annotations

import asyncio
from pathlib import Path
import re
import uuid
import edge_tts
import imageio_ffmpeg

UZBEK_CYRILLIC_CHARS = set("ўқғҳЎҚҒҲ")
UZBEK_WORDS = {
    "assalomu",
    "alaykum",
    "salom",
    "rahmat",
    "yaxshi",
    "nima",
    "qanday",
    "uchun",
    "bilan",
    "hozir",
    "iltimos",
    "yordamchi",
    "xabar",
    "javob",
    "kerak",
    "qabul",
    "tez",
    "orada",
    "band",
    "bosh",
    "bo'laman",
    "sizga",
    "men",
    "siz",
    "va",
    "ham",
}


def strip_markdown_for_tts(text: str) -> str:
    """Remove markdown formatting artifacts so speech sounds natural."""
    cleaned = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    cleaned = re.sub(r"[`*_~>#]", "", cleaned)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def detect_tts_voice(
    text: str,
    voice_uz: str = "uz-UZ-SardorNeural",
    voice_ru: str = "ru-RU-DmitryNeural",
    voice_en: str = "en-US-AndrewNeural",
) -> str:
    """Select an appropriate Edge-TTS neural voice from the reply text."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return voice_uz

    cyrillic_count = sum(1 for ch in letters if "\u0400" <= ch <= "\u04FF")
    if cyrillic_count / len(letters) > 0.25:
        if any(ch in UZBEK_CYRILLIC_CHARS for ch in text):
            return voice_uz
        return voice_ru

    lowered = text.lower()
    if "o'" in lowered or "g'" in lowered or "oʻ" in lowered or "gʻ" in lowered:
        return voice_uz

    words = set(re.findall(r"[a-z']+", lowered))
    if words & UZBEK_WORDS:
        return voice_uz

    return voice_en


def cleanup_files(*paths: Path | None) -> None:
    """Best-effort deletion of temporary media files to save disk space."""
    for path in paths:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


class VoiceService:
    """Generates Telegram-compatible OGG/Opus voice messages for free via Edge-TTS."""

    def __init__(
        self,
        temp_dir: Path,
        voice_uz: str = "uz-UZ-SardorNeural",
        voice_ru: str = "ru-RU-DmitryNeural",
        voice_en: str = "en-US-AndrewNeural",
    ) -> None:
        self.temp_dir = Path(temp_dir)
        self.voice_uz = voice_uz
        self.voice_ru = voice_ru
        self.voice_en = voice_en

    async def synthesize_voice_note(self, text: str) -> tuple[Path, bool]:
        """
        Synthesize speech to an OGG/Opus file when FFmpeg conversion succeeds.

        Returns `(output_path, is_ogg_voice_note)`.
        """
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        spoken_text = strip_markdown_for_tts(text)
        if not spoken_text:
            raise ValueError("Cannot synthesize empty text.")

        voice = detect_tts_voice(
            spoken_text,
            voice_uz=self.voice_uz,
            voice_ru=self.voice_ru,
            voice_en=self.voice_en,
        )
        stem = f"jarvis_{uuid.uuid4().hex[:12]}"
        mp3_path = self.temp_dir / f"{stem}.mp3"
        ogg_path = self.temp_dir / f"{stem}.ogg"

        communicator = edge_tts.Communicate(spoken_text, voice=voice)
        await communicator.save(str(mp3_path))

        converted = await self._convert_mp3_to_ogg_opus(mp3_path, ogg_path)
        if converted:
            cleanup_files(mp3_path)
            return ogg_path, True

        cleanup_files(ogg_path)
        return mp3_path, False

    async def _convert_mp3_to_ogg_opus(self, mp3_path: Path, ogg_path: Path) -> bool:
        """Convert MP3 to mono 48kHz OGG Opus so Telegram renders it as a voice note."""
        try:
            ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return False

        proc = await asyncio.create_subprocess_exec(
            ffmpeg_exe,
            "-y",
            "-i",
            str(mp3_path),
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "libopus",
            "-b:a",
            "32k",
            str(ogg_path),
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        returncode = await proc.wait()
        return returncode == 0 and ogg_path.exists() and ogg_path.stat().st_size > 0
