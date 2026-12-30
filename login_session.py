"""One-shot helper to authorize a fresh Telegram StringSession into the database and exit."""

from __future__ import annotations

import asyncio
import sys

from telethon import TelegramClient, functions
from telethon.errors import PhoneCodeExpiredError, PhoneCodeInvalidError, SessionPasswordNeededError
from telethon.sessions import StringSession

from jarvis.config import Settings
from jarvis.database import Database


async def refresh_session() -> None:
    """Authenticate once, store StringSession in DB, and disconnect immediately."""
    settings = Settings.from_env(".env")
    async with Database(settings.db_path, settings.max_history_messages, settings.database_url) as db:
        await db.set_setting("telegram_session", "")
        await db.set_setting("telegram_session_lease", "")

        client = TelegramClient(
            StringSession(),
            settings.api_id,
            settings.api_hash,
            device_model="Jarvis Assistant",
            system_version="Cloud/PC",
            app_version="1.0.0",
        )
        await client.connect()
        try:
            phone = settings.phone_number or input("Telefon raqamingiz (+998...): ").strip()
            sent = await client.send_code_request(phone)
            print(f"📨 Kod yuborildi ({type(sent.type).__name__}).", flush=True)
            while True:
                code = input("Telegram kodini kiriting (yoki 'resend'): ").strip()
                if code.lower() == "resend":
                    sent = await client(functions.auth.ResendCodeRequest(phone, sent.phone_code_hash))
                    print(f"🔁 Kod qayta yuborildi ({type(sent.type).__name__}).", flush=True)
                    continue
                if not code:
                    continue
                try:
                    await client.sign_in(phone=phone, code=code, phone_code_hash=sent.phone_code_hash)
                    break
                except PhoneCodeInvalidError:
                    print("❌ Kod noto'g'ri, qayta tekshirib kiriting (yoki 'resend' yozing):", flush=True)
                except PhoneCodeExpiredError:
                    sent = await client.send_code_request(phone)
                    print(f"⏰ Eski kod eskirgan, yangi kod yuborildi ({type(sent.type).__name__}).", flush=True)
                except SessionPasswordNeededError:
                    pwd = input("2FA parolingizni kiriting: ").strip()
                    await client.sign_in(password=pwd)
                    break

            await db.set_setting("telegram_session", client.session.save())
            me = await client.get_me()
            print(f"✅ Yangi sessiya bazaga saqlandi: {me.first_name} (ID: {me.id})", flush=True)
        finally:
            await client.disconnect()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.run(refresh_session(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(refresh_session())
