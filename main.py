"""Entry point for running the Jarvis Telegram Userbot."""

from __future__ import annotations

import asyncio
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys

from jarvis.ai_service import AIService
from jarvis.bot import JarvisBot
from jarvis.config import Settings
from jarvis.database import Database
from jarvis.health import start_health_server
from jarvis.voice_service import VoiceService


def configure_logging(log_dir: Path) -> None:
    """Configure concise console and size-capped rotating file logging."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "jarvis.log"
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=512 * 1024,
        backupCount=1,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers.clear()
    root.addHandler(console_handler)
    root.addHandler(file_handler)

    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)


async def run_bot() -> int:
    """Load settings, validate credentials, and run JarvisBot."""
    settings = Settings.from_env(".env")
    missing = settings.validate_required()
    if missing:
        print(
            "❌ Quyidagi majburiy sozlamalar topilmadi: "
            + ", ".join(missing)
            + "\n👉 Sozlash uchun `.venv\\Scripts\\python.exe setup_env.py` buyrug'ini ishga tushiring "
            + "yoki `.env.example` faylidan `.env` yarating."
        )
        return 1

    provider = settings.resolve_ai_provider()
    db = Database(
        db_path=settings.db_path,
        max_history_per_chat=settings.max_history_messages,
        database_url=settings.database_url,
    )
    ai = AIService(
        provider=provider,
        gemini_api_key=settings.gemini_api_key,
        gemini_model=settings.gemini_model,
        groq_api_key=settings.groq_api_key,
        groq_chat_model=settings.groq_chat_model,
        groq_stt_model=settings.groq_stt_model,
    )
    voice = VoiceService(
        temp_dir=settings.temp_dir,
        voice_uz=settings.tts_voice_uz,
        voice_ru=settings.tts_voice_ru,
        voice_en=settings.tts_voice_en,
    )

    bot = JarvisBot(settings=settings, db=db, ai=ai, voice=voice)
    db_label = "Neon PostgreSQL" if settings.uses_postgres else "SQLite"
    print(f"🤖 Jarvis yordamchi ishga tushmoqda ({provider.upper()} AI | {db_label})...")

    health_server = None
    port_raw = os.getenv("PORT", "").strip()
    if port_raw.isdigit() and int(port_raw) > 0:
        health_server = await start_health_server(int(port_raw))

    try:
        await bot.start()
    finally:
        if health_server is not None:
            health_server.close()
            await health_server.wait_closed()
    return 0


def main() -> None:
    """CLI main entry point."""
    settings = Settings.from_env(".env")
    configure_logging(settings.data_dir)
    try:
        if sys.platform == "win32":
            exit_code = asyncio.run(run_bot(), loop_factory=asyncio.SelectorEventLoop)
        else:
            exit_code = asyncio.run(run_bot())
    except KeyboardInterrupt:
        print("\n👋 Jarvis to'xtatildi.")
        exit_code = 0
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
