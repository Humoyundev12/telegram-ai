"""Tests for configuration loading and validation."""

from __future__ import annotations

from pathlib import Path
from jarvis.config import Settings


def test_settings_from_env_and_validation(tmp_path: Path, monkeypatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "TELEGRAM_API_ID=123456",
                "TELEGRAM_API_HASH=abc123hash",
                "GEMINI_API_KEY=AQ.test_key",
                "DATABASE_URL=postgresql://user:pass@localhost/db",
                "OWNER_NAME=Azizbek",
                "VOICE_REPLY_MODE=always",
                "MAX_HISTORY_MESSAGES=12",
            ]
        ),
        encoding="utf-8",
    )
    for key in (
        "TELEGRAM_API_ID",
        "TELEGRAM_API_HASH",
        "GEMINI_API_KEY",
        "GROQ_API_KEY",
        "DATABASE_URL",
        "AI_PROVIDER",
        "OWNER_NAME",
        "VOICE_REPLY_MODE",
        "MAX_HISTORY_MESSAGES",
    ):
        monkeypatch.delenv(key, raising=False)

    settings = Settings.from_env(env_file)
    assert settings.api_id == 123456
    assert settings.api_hash == "abc123hash"
    assert settings.gemini_api_key == "AQ.test_key"
    assert settings.uses_postgres is True
    assert settings.resolve_ai_provider() == "gemini"
    assert settings.owner_name == "Azizbek"
    assert settings.voice_reply_mode == "always"
    assert settings.max_history_messages == 12
    assert settings.validate_required() == []


def test_settings_missing_required(tmp_path: Path, monkeypatch) -> None:
    for key in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH", "GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(key, raising=False)

    settings = Settings.from_env(tmp_path / "missing.env")
    assert settings.validate_required() == [
        "TELEGRAM_API_ID",
        "TELEGRAM_API_HASH",
        "GEMINI_API_KEY (yoki GROQ_API_KEY)",
    ]
