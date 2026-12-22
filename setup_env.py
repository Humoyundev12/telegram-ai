"""Interactive .env configuration helper for Jarvis Telegram Assistant."""

from __future__ import annotations

from pathlib import Path


def prompt_non_empty(label: str, default: str = "") -> str:
    """Prompt until a non-empty value (or default) is entered."""
    while True:
        suffix = f" [{default}]" if default else ""
        value = input(f"{label}{suffix}: ").strip()
        if value:
            return value
        if default:
            return default
        print("⚠️ Bu maydon bo'sh bo'lishi mumkin emas.")


def main() -> None:
    """Create or update `.env` interactively."""
    print("🛠️ Jarvis Telegram Yordamchi — Tezkor sozlash")
    print("Telegram API ID va API Hash ni https://my.telegram.org saytidan olishingiz mumkin.")
    print("Gemini API kalitini https://aistudio.google.com/apikey saytidan olishingiz mumkin.\n")

    while True:
        api_id_raw = prompt_non_empty("1. TELEGRAM_API_ID (raqam)")
        if api_id_raw.isdigit() and int(api_id_raw) > 0:
            break
        print("⚠️ TELEGRAM_API_ID musbat butun son bo'lishi kerak.")

    api_hash = prompt_non_empty("2. TELEGRAM_API_HASH")
    phone = input("3. TELEGRAM_PHONE (masalan +998901234567, ixtiyoriy): ").strip()
    database_url = input("4. DATABASE_URL (PostgreSQL URL, bo'sh qoldirsangiz SQLite): ").strip()
    gemini_key = prompt_non_empty("5. GEMINI_API_KEY")
    owner_name = prompt_non_empty("6. Ismingiz (Jarvis kimning nomidan javob bersin)", "Foydalanuvchi")
    voice_mode = prompt_non_empty("7. Ovozli javob rejimi (mirror / always / text)", "mirror").lower()
    if voice_mode not in {"mirror", "always", "text"}:
        voice_mode = "mirror"

    env_content = "\n".join(
        [
            f"TELEGRAM_API_ID={api_id_raw}",
            f"TELEGRAM_API_HASH={api_hash}",
            f"TELEGRAM_PHONE={phone}",
            f"DATABASE_URL={database_url}",
            "AI_PROVIDER=gemini",
            f"GEMINI_API_KEY={gemini_key}",
            "GEMINI_MODEL=gemini-3.5-flash-lite",
            f"OWNER_NAME={owner_name}",
            f"VOICE_REPLY_MODE={voice_mode}",
            "AUTO_REPLY_ENABLED=true",
            "REPLY_IN_GROUPS=false",
            "MAX_HISTORY_MESSAGES=20",
            "TTS_VOICE_UZ=uz-UZ-SardorNeural",
            "TTS_VOICE_RU=ru-RU-DmitryNeural",
            "TTS_VOICE_EN=en-US-AndrewNeural",
            "",
        ]
    )

    env_path = Path(".env")
    env_path.write_text(env_content, encoding="utf-8")
    print(f"\n✅ Sozlamalar {env_path.resolve()} fayliga saqlandi.")
    print("Endi botni ishga tushiring: .\\.venv\\Scripts\\python.exe main.py")


if __name__ == "__main__":
    main()
