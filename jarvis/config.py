"""Configuration loader for Jarvis Telegram Assistant."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

DEFAULT_PERSONA = (
    "Sen {owner_name}ning shaxsiy AI yordamchisi (Jarvis) san. "
    "Foydalanuvchi hozir band bo'lganida yoki xabar kelganda uning nomidan xushmuomala, "
    "aniq, tabiiy va foydali javob ber. Suhbatdosh qaysi tilda yozsa yoki gapirsa "
    "(o'zbek, rus, ingliz va h.k.), o'sha tilda javob qaytar. "
    "Hech qachon o'zingni yolg'on bilan xo'jayiningni o'zi deb ko'rsatma: "
    "kerakli joyda uning shaxsiy yordamchisi ekaningni muloyimlik bilan bildir. "
    "Agar suhbatdosh uchrashuv belgilamoqchi bo'lsa, muhim topshiriq qoldirsa yoki "
    "shoshilinch xabar yetkazishni so'rasa, javobingning eng oxirida alohida qatorda "
    "`[JARVIS_TASK: <qisqa mazmun>]` tegini qo'sh."
)

VALID_VOICE_MODES = ("mirror", "always", "text")
VALID_AI_PROVIDERS = ("auto", "gemini", "groq")


def _parse_bool(value: str | None, default: bool) -> bool:
    """Parse common boolean environment variable values."""
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "ha", "on"}


def _parse_int(value: str | None, default: int) -> int:
    """Parse integer environment variable values with fallback."""
    if value is None or value.strip() == "":
        return default
    try:
        return int(value.strip())
    except ValueError as exc:
        raise ValueError(f"Invalid integer setting: {value!r}") from exc


@dataclass(slots=True)
class Settings:
    """Runtime settings loaded from environment variables or a .env file."""

    api_id: int
    api_hash: str
    gemini_api_key: str = ""
    groq_api_key: str = ""
    ai_provider: str = "auto"
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_chat_model: str = "llama-3.3-70b-versatile"
    groq_stt_model: str = "whisper-large-v3-turbo"
    database_url: str = ""
    phone_number: str = ""
    owner_name: str = "Foydalanuvchi"
    voice_reply_mode: str = "mirror"
    tts_voice_uz: str = "uz-UZ-SardorNeural"
    tts_voice_ru: str = "ru-RU-DmitryNeural"
    tts_voice_en: str = "en-US-AndrewNeural"
    auto_reply_enabled: bool = True
    reply_in_groups: bool = False
    max_history_messages: int = 20
    assistant_persona: str = DEFAULT_PERSONA
    data_dir: Path = Path("data")
    db_path: Path = Path("data/jarvis.db")
    session_path: Path = Path("data/jarvis_user")
    temp_dir: Path = Path("data/tmp")

    @classmethod
    def from_env(cls, env_file: str | Path | None = ".env") -> "Settings":
        """Load configuration from `.env` and process environment variables."""
        if env_file is not None and Path(env_file).exists():
            load_dotenv(env_file, override=False)

        api_id = _parse_int(os.getenv("TELEGRAM_API_ID"), 0)
        api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
        gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
        database_url = os.getenv("DATABASE_URL", "").strip()

        ai_provider = os.getenv("AI_PROVIDER", "auto").strip().lower()
        if ai_provider not in VALID_AI_PROVIDERS:
            ai_provider = "auto"

        voice_mode = os.getenv("VOICE_REPLY_MODE", "mirror").strip().lower()
        if voice_mode not in VALID_VOICE_MODES:
            voice_mode = "mirror"

        data_dir = Path(os.getenv("JARVIS_DATA_DIR", "data"))
        db_path = Path(os.getenv("JARVIS_DB_PATH", str(data_dir / "jarvis.db")))
        session_path = Path(os.getenv("TELEGRAM_SESSION_PATH", str(data_dir / "jarvis_user")))
        temp_dir = Path(os.getenv("JARVIS_TEMP_DIR", str(data_dir / "tmp")))

        return cls(
            api_id=api_id,
            api_hash=api_hash,
            gemini_api_key=gemini_api_key,
            groq_api_key=groq_api_key,
            ai_provider=ai_provider,
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
            groq_chat_model=os.getenv("GROQ_CHAT_MODEL", "llama-3.3-70b-versatile").strip(),
            groq_stt_model=os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo").strip(),
            database_url=database_url,
            phone_number=os.getenv("TELEGRAM_PHONE", "").strip(),
            owner_name=os.getenv("OWNER_NAME", "Foydalanuvchi").strip() or "Foydalanuvchi",
            voice_reply_mode=voice_mode,
            tts_voice_uz=os.getenv("TTS_VOICE_UZ", "uz-UZ-SardorNeural").strip(),
            tts_voice_ru=os.getenv("TTS_VOICE_RU", "ru-RU-DmitryNeural").strip(),
            tts_voice_en=os.getenv("TTS_VOICE_EN", "en-US-AndrewNeural").strip(),
            auto_reply_enabled=_parse_bool(os.getenv("AUTO_REPLY_ENABLED"), True),
            reply_in_groups=_parse_bool(os.getenv("REPLY_IN_GROUPS"), False),
            max_history_messages=max(2, _parse_int(os.getenv("MAX_HISTORY_MESSAGES"), 20)),
            assistant_persona=os.getenv("ASSISTANT_PERSONA", DEFAULT_PERSONA).strip() or DEFAULT_PERSONA,
            data_dir=data_dir,
            db_path=db_path,
            session_path=session_path,
            temp_dir=temp_dir,
        )

    @property
    def uses_postgres(self) -> bool:
        """Return True when a PostgreSQL connection URL is configured."""
        return self.database_url.startswith(("postgres://", "postgresql://"))

    def ensure_directories(self) -> None:
        """Create required temporary and local data directories if missing."""
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        if not self.uses_postgres:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.session_path.parent.mkdir(parents=True, exist_ok=True)

    def resolve_ai_provider(self) -> str:
        """Resolve which AI backend to use ('gemini' or 'groq')."""
        if self.ai_provider == "gemini" or (self.ai_provider == "auto" and self.gemini_api_key):
            return "gemini"
        if self.ai_provider == "groq" or (self.ai_provider == "auto" and self.groq_api_key):
            return "groq"
        return ""

    def validate_required(self) -> list[str]:
        """Return a list of missing required configuration keys."""
        missing: list[str] = []
        if self.api_id <= 0:
            missing.append("TELEGRAM_API_ID")
        if not self.api_hash:
            missing.append("TELEGRAM_API_HASH")
        if not self.gemini_api_key and not self.groq_api_key:
            missing.append("GEMINI_API_KEY (yoki GROQ_API_KEY)")
        return missing
