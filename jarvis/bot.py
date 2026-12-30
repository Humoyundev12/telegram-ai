"""Telegram Userbot core powered by Telethon, SQLite, Groq AI, and Edge-TTS."""

from __future__ import annotations

import asyncio
from collections import defaultdict
import logging
import os
from pathlib import Path
import signal
from typing import Any
import uuid
from telethon import TelegramClient, events, functions
from telethon.errors import AuthKeyDuplicatedError, FloodWaitError, SessionPasswordNeededError
from telethon.sessions import StringSession

from jarvis.ai_service import AIService
from jarvis.config import Settings, VALID_VOICE_MODES
from jarvis.database import Database
from jarvis.voice_service import VoiceService, cleanup_files

logger = logging.getLogger("jarvis.bot")

TELEGRAM_SERVICE_USER_ID = 777000

HELP_TEXT = """🤖 **Jarvis Yordamchi — Boshqaruv buyruqlari** (Saved Messages ichida yozing):

• `!jarvis status` — Bot holati, baza hajmi va statistikani ko'rish
• `!jarvis on` / `!jarvis off` — Avto-javobni yoqish / o'chirish
• `!jarvis voice mirror|always|text` — Ovozli javob rejimi:
  - `mirror`: ovozli xabarga ovozli, matnga matnli javob
  - `always`: barcha javoblarni ovozli yuborish
  - `text`: faqat matnli javob
• `!jarvis away <sabab>` — Bandlik sababini belgilash (masalan: `!jarvis away Majlisdaman, 18:00 da bo'sh bo'laman`)
• `!jarvis away clear` — Bandlik sababini tozalash
• `!jarvis tasks` — Suhbatdoshlar qoldirgan vazifa/topshiriqlarni ko'rish
• `!jarvis done <id>` — Vazifani bajarilgan deb belgilash
• `!jarvis chat on|off|reset <chat_id>` — Alohida chat uchun avto-javobni boshqarish
• `!jarvis note <chat_id> <izoh>` — Kontakt haqida Jarvisga eslatma qoldirish
• `!jarvis cleanup` — Eski tarixni qisqartirish, vaqtinchalik fayllarni o'chirish va DBni siqish
• `!jarvis help` — Shu yordam xabarini ko'rsatish"""


def format_bytes(num_bytes: int) -> str:
    """Format byte count into a human-readable string."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{num_bytes} B"


def resolve_sender_name(sender: Any, chat_id: int) -> tuple[str, str | None]:
    """Extract display name and username safely from a Telethon User/Chat object."""
    if sender is None:
        return f"User {chat_id}", None
    first = getattr(sender, "first_name", "") or ""
    last = getattr(sender, "last_name", "") or ""
    title = getattr(sender, "title", "") or ""
    username = getattr(sender, "username", None)
    full_name = " ".join(part for part in (first, last) if part).strip() or title.strip()
    if not full_name:
        full_name = f"@{username}" if username else f"Chat {chat_id}"
    return full_name, username


def is_voice_or_audio_message(message: Any) -> bool:
    """Return True if the Telethon message carries voice, audio, or video note media."""
    return bool(
        getattr(message, "voice", None)
        or getattr(message, "audio", None)
        or getattr(message, "video_note", None)
    )


class JarvisBot:
    """Coordinates Telegram events, PostgreSQL/SQLite state, Gemini/Groq AI, and Edge-TTS."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        ai: AIService,
        voice: VoiceService,
        client: TelegramClient | None = None,
    ) -> None:
        self.settings = settings
        self.db = db
        self.ai = ai
        self.voice = voice
        self.client = client
        self.me_id: int | None = None
        self._instance_id = uuid.uuid4().hex[:12]
        self._stop_event = asyncio.Event()
        self._chat_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)

    def _build_client(self, session_str: str = "") -> TelegramClient:
        """Create a configured Telethon client instance."""
        client_kwargs = {
            "connection_retries": None,
            "retry_delay": 5,
            "timeout": 20,
            "auto_reconnect": True,
            "device_model": "Jarvis Assistant",
            "system_version": "Cloud/PC",
            "app_version": "1.0.0",
        }
        if self.db.is_postgres:
            return TelegramClient(
                StringSession(session_str),
                self.settings.api_id,
                self.settings.api_hash,
                **client_kwargs,
            )
        return TelegramClient(
            str(self.settings.session_path),
            self.settings.api_id,
            self.settings.api_hash,
            **client_kwargs,
        )

    def _install_signal_handlers(self) -> None:
        """Ensure SIGTERM/SIGINT triggers clean Telegram disconnect and lease release."""
        loop = asyncio.get_running_loop()

        def _request_stop() -> None:
            self._stop_event.set()
            if self.client is not None and self.client.is_connected():
                loop.create_task(self.client.disconnect())

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, _request_stop)
            except NotImplementedError:
                pass

    async def _lease_heartbeat_loop(self) -> None:
        """Keep our exclusive Telegram session lease alive while running."""
        while not self._stop_event.is_set():
            try:
                await self.db.try_acquire_session_lease(self._instance_id, ttl_seconds=30)
            except Exception as exc:
                logger.warning("Session lease renewal failed: %s", exc)
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=10.0)
            except asyncio.TimeoutError:
                continue

    async def start(self) -> None:
        """Connect DB, acquire exclusive session lease, authenticate Telegram, and run."""
        self.settings.ensure_directories()
        self._purge_temp_dir()
        await self.db.connect()
        self._install_signal_handlers()

        lease_task: asyncio.Task[None] | None = None
        try:
            saved_session = ""
            if self.db.is_postgres:
                saved_session = (await self.db.get_setting("telegram_session", "")) or ""
                if not saved_session and os.getenv("RENDER", "").lower() == "true":
                    logger.warning(
                        "No Telegram session in DB yet; waiting for login_session.py to save one..."
                    )
                    print(
                        "⏳ Telegram sessiyasi kutilmoqda (lokal kompyuterda login_session.py ni bajaring)...",
                        flush=True,
                    )
                    while not self._stop_event.is_set() and not saved_session:
                        await asyncio.sleep(5)
                        saved_session = (await self.db.get_setting("telegram_session", "")) or ""

            if self._stop_event.is_set():
                return

            if self.db.is_postgres:
                while not self._stop_event.is_set():
                    if await self.db.try_acquire_session_lease(self._instance_id, ttl_seconds=30):
                        break
                    logger.info("Waiting for previous instance to release Telegram session lease...")
                    await asyncio.sleep(3)

                if self._stop_event.is_set():
                    return
                lease_task = asyncio.create_task(self._lease_heartbeat_loop())

            if self.client is None:
                self.client = self._build_client(saved_session)

            print("🔐 Telegramga ulanilmoqda...", flush=True)
            await self._ensure_authorized()

            if self.db.is_postgres and isinstance(self.client.session, StringSession):
                await self.db.set_setting("telegram_session", self.client.session.save())

            me = await self.client.get_me()
            self.me_id = int(me.id)
            print(f"✅ Jarvis ishga tushdi: {resolve_sender_name(me, self.me_id)[0]} (ID: {self.me_id})", flush=True)

            self.client.add_event_handler(self._on_new_message, events.NewMessage())
            logger.info("Jarvis userbot started as %s (id=%s)", resolve_sender_name(me, self.me_id)[0], self.me_id)

            while not self._stop_event.is_set():
                try:
                    if not self.client.is_connected():
                        await self.client.connect()
                    await self.client.run_until_disconnected()
                    break
                except (ConnectionError, OSError, asyncio.TimeoutError) as exc:
                    if self._stop_event.is_set():
                        break
                    logger.warning("Telegram connection interrupted (%s); reconnecting in 5s...", exc)
                    await asyncio.sleep(5)
        finally:
            self._stop_event.set()
            if lease_task is not None:
                lease_task.cancel()
                try:
                    await lease_task
                except asyncio.CancelledError:
                    pass
            if self.client is not None and self.client.is_connected():
                try:
                    await self.client.disconnect()
                except Exception:
                    pass
            if self.db.is_postgres:
                try:
                    await self.db.release_session_lease(self._instance_id)
                except Exception:
                    pass
            await self.db.close()

    async def _ensure_authorized(self) -> None:
        """Connect Telegram client and guide interactive login with delivery-channel info."""
        assert self.client is not None
        try:
            await self.client.connect()
            authorized = await self.client.is_user_authorized()
        except AuthKeyDuplicatedError:
            logger.warning("Saved Telegram session was invalidated (AuthKeyDuplicatedError); resetting session.")
            await self.client.disconnect()
            if self.db.is_postgres:
                await self.db.set_setting("telegram_session", "")
                self.client = self._build_client("")
                await self.client.connect()
                authorized = await self.client.is_user_authorized()
            else:
                raise

        if authorized:
            return

        if self.db.is_postgres and os.getenv("RENDER", "").lower() == "true":
            await self._wait_for_db_session()
            return

        phone = self.settings.phone_number
        try:
            while not phone:
                phone = (await asyncio.to_thread(input, "Telefon raqamingiz (+998...): ")).strip()
        except EOFError:
            if self.db.is_postgres:
                await self._wait_for_db_session()
                return
            raise

        try:
            sent = await self.client.send_code_request(phone)
        except FloodWaitError as exc:
            raise RuntimeError(
                f"Telegram kod yuborishni vaqtincha chekladi: {exc.seconds} soniya kuting."
            ) from exc

        code_type = type(sent.type).__name__
        channel_hint = {
            "SentCodeTypeApp": "Telegram ilovasi ichidagi rasmiy 'Telegram' chatiga (SMS ga emas!)",
            "SentCodeTypeSms": "SMS xabar orqali telefoningizga",
            "SentCodeTypeCall": "Telefon qo'ng'irog'i orqali",
            "SentCodeTypeFragmentSms": "Fragment / SMS orqali",
        }.get(code_type, code_type)

        print(f"📨 Kod yuborildi ({code_type}): {channel_hint}", flush=True)
        logger.info("Verification code sent via %s", code_type)

        try:
            while True:
                raw = (
                    await asyncio.to_thread(
                        input,
                        "Please enter the code you received (or 'resend'): ",
                    )
                ).strip()
                if raw.lower() == "resend":
                    sent = await self.client(functions.auth.ResendCodeRequest(phone, sent.phone_code_hash))
                    next_type = type(sent.type).__name__
                    print(f"🔁 Kod qayta yuborildi ({next_type}).", flush=True)
                    continue
                if not raw:
                    continue
                try:
                    await self.client.sign_in(phone=phone, code=raw, phone_code_hash=sent.phone_code_hash)
                    break
                except SessionPasswordNeededError:
                    password = (await asyncio.to_thread(input, "2FA parolingizni kiriting: ")).strip()
                    await self.client.sign_in(password=password)
                    break
        except EOFError:
            if self.db.is_postgres:
                await self._wait_for_db_session()
                return
            raise

    async def _wait_for_db_session(self) -> None:
        """Poll Neon DB until an authorized session string is saved externally."""
        logger.warning("Non-interactive environment: waiting for telegram_session in DB...")
        if self.client is not None and self.client.is_connected():
            await self.client.disconnect()
        while not self._stop_event.is_set():
            saved = (await self.db.get_setting("telegram_session", "")) or ""
            if saved:
                self.client = self._build_client(saved)
                await self.client.connect()
                if await self.client.is_user_authorized():
                    return
                await self.client.disconnect()
            await asyncio.sleep(5)

    def _purge_temp_dir(self) -> int:
        """Delete any leftover temporary media files to keep disk usage minimal."""
        removed = 0
        if self.settings.temp_dir.exists():
            for item in self.settings.temp_dir.iterdir():
                if item.is_file():
                    try:
                        item.unlink()
                        removed += 1
                    except OSError:
                        pass
        return removed

    async def _is_auto_reply_active(self, chat_id: int) -> bool:
        """Determine whether auto-reply is active for a specific chat."""
        chat = await self.db.get_chat(chat_id)
        if chat is not None and chat.auto_reply_override is not None:
            return chat.auto_reply_override == "on"

        stored = await self.db.get_setting("auto_reply")
        if stored is not None:
            return stored == "on"
        return self.settings.auto_reply_enabled

    async def _get_voice_mode(self) -> str:
        """Return active voice reply mode ('mirror', 'always', or 'text')."""
        mode = await self.db.get_setting("voice_mode", self.settings.voice_reply_mode)
        return mode if mode in VALID_VOICE_MODES else self.settings.voice_reply_mode

    async def _on_new_message(self, event: events.NewMessage.Event) -> None:
        """Primary Telegram message router."""
        try:
            await self._route_new_message(event)
        except Exception as exc:
            logger.exception("Error while handling message in chat %s: %s", getattr(event, "chat_id", "?"), exc)

    async def _route_new_message(self, event: events.NewMessage.Event) -> None:
        """Inspect incoming message and dispatch owner command or AI auto-reply."""
        message = event.message
        if message is None or getattr(message, "action", None) is not None:
            return

        chat_id = int(event.chat_id)
        raw_text = (event.raw_text or "").strip()

        # Owner commands inside Saved Messages ("me")
        if self.me_id is not None and chat_id == self.me_id:
            if raw_text.lower().startswith("!jarvis"):
                logger.info("Owner command received: %s", raw_text)
                reply_text = await self.handle_owner_command(raw_text)
                await event.reply(reply_text)
            return

        # Never auto-reply to our own outgoing messages in other chats
        if event.out:
            return

        if event.is_private:
            if chat_id == TELEGRAM_SERVICE_USER_ID:
                return
            sender = await event.get_sender()
            if getattr(sender, "bot", False):
                return
            chat_type = "private"
        elif event.is_group:
            if not self.settings.reply_in_groups:
                return
            is_mentioned = bool(getattr(message, "mentioned", False))
            is_reply_to_me = False
            if message.is_reply:
                replied = await event.get_reply_message()
                is_reply_to_me = bool(replied and getattr(replied, "sender_id", None) == self.me_id)
            if not (is_mentioned or is_reply_to_me):
                return
            sender = await event.get_sender()
            if getattr(sender, "bot", False):
                return
            chat_type = "group"
        else:
            return

        async with self._chat_locks[chat_id]:
            await self._process_incoming_chat_message(
                event=event,
                chat_id=chat_id,
                sender=sender,
                chat_type=chat_type,
                raw_text=raw_text,
            )

    async def _process_incoming_chat_message(
        self,
        event: events.NewMessage.Event,
        chat_id: int,
        sender: Any,
        chat_type: str,
        raw_text: str,
    ) -> None:
        """Transcribe voice if needed, query Groq AI, persist compactly, and reply."""
        sender_name, username = resolve_sender_name(sender, chat_id)
        await self.db.upsert_chat(
            chat_id=chat_id,
            full_name=sender_name,
            username=username,
            chat_type=chat_type,
        )

        if not await self._is_auto_reply_active(chat_id):
            return

        message = event.message
        has_voice = is_voice_or_audio_message(message)
        user_content_parts: list[str] = []

        if has_voice:
            transcript = await self._download_and_transcribe(event, chat_id, int(message.id))
            if transcript:
                user_content_parts.append(f"[Ovozli xabar transkripsiyasi]: {transcript}")
            elif not raw_text:
                await event.reply(
                    f"Assalomu alaykum! Men {self.settings.owner_name}ning yordamchisiman. "
                    "Ovozli xabarni eshita olmadim, iltimos matn ko'rinishida yozing yoki qayta yuboring."
                )
                return

        if raw_text:
            user_content_parts.append(raw_text)

        combined_input = "\n".join(user_content_parts).strip()
        if not combined_input:
            return

        await self.db.add_message(
            chat_id=chat_id,
            role="user",
            content=combined_input,
            msg_type="voice" if has_voice else "text",
        )

        voice_mode = await self._get_voice_mode()
        should_send_voice = (voice_mode == "always") or (voice_mode == "mirror" and has_voice)
        action_name = "record-audio" if should_send_voice else "typing"

        history = await self.db.get_recent_history(chat_id)
        chat_record = await self.db.get_chat(chat_id)
        away_reason = await self.db.get_setting("away_reason")

        async with self.client.action(chat_id, action_name):
            reply = await self.ai.generate_reply(
                sender_name=sender_name,
                user_message=combined_input,
                history=history,
                owner_name=self.settings.owner_name,
                persona=self.settings.assistant_persona,
                away_reason=away_reason,
                contact_notes=chat_record.notes if chat_record else None,
                is_voice=has_voice,
            )

            await self._deliver_reply(
                event=event,
                chat_id=chat_id,
                reply_text=reply.text,
                should_send_voice=should_send_voice,
            )
            logger.info(
                "Replied to %s (%s) via %s",
                sender_name,
                chat_id,
                "voice" if should_send_voice else "text",
            )

        await self.db.add_message(
            chat_id=chat_id,
            role="assistant",
            content=reply.text,
            msg_type="voice" if should_send_voice else "text",
        )

        if reply.task_summary:
            task_id = await self.db.create_task(chat_id, sender_name, reply.task_summary)
            await self._notify_owner_task(task_id, chat_id, sender_name, reply.task_summary)

    async def _download_and_transcribe(
        self,
        event: events.NewMessage.Event,
        chat_id: int,
        message_id: int,
    ) -> str:
        """Download temporary voice media, transcribe via Groq, and delete media immediately."""
        self.settings.temp_dir.mkdir(parents=True, exist_ok=True)
        temp_base = self.settings.temp_dir / f"in_{chat_id}_{message_id}"
        downloaded_path: Path | None = None
        try:
            raw_path = await event.message.download_media(file=str(temp_base))
            if not raw_path:
                return ""
            downloaded_path = Path(raw_path)
            return await self.ai.transcribe_audio(downloaded_path)
        except Exception as exc:
            logger.exception("Voice transcription failed for chat %s: %s", chat_id, exc)
            return ""
        finally:
            cleanup_files(downloaded_path)

    async def _deliver_reply(
        self,
        event: events.NewMessage.Event,
        chat_id: int,
        reply_text: str,
        should_send_voice: bool,
    ) -> None:
        """Send reply as an OGG voice note (with text caption) or plain text."""
        if not should_send_voice:
            await event.reply(reply_text)
            return

        audio_path: Path | None = None
        try:
            audio_path, is_ogg = await self.voice.synthesize_voice_note(reply_text)
            caption = reply_text if len(reply_text) <= 1024 else None
            await self.client.send_file(
                chat_id,
                file=str(audio_path),
                voice_note=is_ogg,
                caption=caption,
                reply_to=event.message.id,
            )
            if caption is None:
                await event.reply(reply_text)
        except Exception as exc:
            logger.warning("TTS voice reply failed, falling back to text: %s", exc)
            await event.reply(reply_text)
        finally:
            cleanup_files(audio_path)

    async def _notify_owner_task(
        self,
        task_id: int,
        chat_id: int,
        sender_name: str,
        summary: str,
    ) -> None:
        """Forward captured tasks/appointments to the owner's Saved Messages."""
        if self.me_id is None:
            return
        notice = (
            f"📌 **Yangi topshiriq #{task_id}**\n"
            f"👤 Kimdan: {sender_name} (`{chat_id}`)\n"
            f"📝 Mazmuni: {summary}\n\n"
            f"Yopish uchun: `!jarvis done {task_id}`"
        )
        try:
            await self.client.send_message("me", notice)
        except Exception as exc:
            logger.warning("Could not notify owner in Saved Messages: %s", exc)

    async def handle_owner_command(self, raw_text: str) -> str:
        """Process `!jarvis ...` management commands sent by the owner in Saved Messages."""
        parts = raw_text.strip().split(maxsplit=3)
        if len(parts) < 2:
            return HELP_TEXT

        subcommand = parts[1].lower()

        if subcommand in {"help", "yordam"}:
            return HELP_TEXT

        if subcommand == "on":
            await self.db.set_setting("auto_reply", "on")
            return "✅ Jarvis avto-javobi **yoqildi**."

        if subcommand == "off":
            await self.db.set_setting("auto_reply", "off")
            return "⏸ Jarvis avto-javobi **o'chirildi**."

        if subcommand == "voice":
            if len(parts) < 3 or parts[2].lower() not in VALID_VOICE_MODES:
                return "❌ Noto'g'ri rejim. Tanlang: `!jarvis voice mirror`, `always` yoki `text`."
            mode = parts[2].lower()
            await self.db.set_setting("voice_mode", mode)
            return f"🎙 Ovozli javob rejimi **`{mode}`** ga o'zgartirildi."

        if subcommand == "away":
            reason = raw_text.strip()[len(parts[0]):].strip()[len(parts[1]):].strip()
            if not reason:
                current = await self.db.get_setting("away_reason") or "Belgilanmagan"
                return f"ℹ️ Hozirgi bandlik sababi: {current}"
            if reason.lower() == "clear":
                await self.db.set_setting("away_reason", "")
                return "🧹 Bandlik sababi tozalandi."
            await self.db.set_setting("away_reason", reason)
            return f"📝 Bandlik sababi saqlandi: _{reason}_"

        if subcommand == "tasks":
            tasks = await self.db.list_tasks(status="pending")
            if not tasks:
                return "✅ Hozircha bajarilmagan vazifalar yo'q."
            lines = ["📋 **Bajarilmagan topshiriqlar:**"]
            for t in tasks:
                lines.append(f"• `#{t.id}` — **{t.requester_name}** (`{t.chat_id}`): {t.summary}")
            lines.append("\nBajarilgan deb belgilash: `!jarvis done <id>`")
            return "\n".join(lines)

        if subcommand == "done":
            if len(parts) < 3 or not parts[2].isdigit():
                return "❌ Foydalanish: `!jarvis done <vazifa_id>`"
            task_id = int(parts[2])
            ok = await self.db.complete_task(task_id)
            return (
                f"✅ Vazifa `#{task_id}` bajarildi."
                if ok
                else f"❌ `#{task_id}` raqamli faol vazifa topilmadi."
            )

        if subcommand == "chat":
            if len(parts) < 4:
                return "❌ Foydalanish: `!jarvis chat on|off|reset <chat_id>`"
            action = parts[2].lower()
            try:
                target_chat_id = int(parts[3].strip())
            except ValueError:
                return "❌ `<chat_id>` raqam bo'lishi kerak."
            if action == "reset":
                await self.db.set_chat_override(target_chat_id, None)
                return f"🔄 Chat `{target_chat_id}` umumiy rejimga qaytarildi."
            if action in {"on", "off"}:
                await self.db.set_chat_override(target_chat_id, action)
                return f"✅ Chat `{target_chat_id}` uchun avto-javob: **{action}**."
            return "❌ Foydalanish: `!jarvis chat on|off|reset <chat_id>`"

        if subcommand == "note":
            if len(parts) < 4:
                return "❌ Foydalanish: `!jarvis note <chat_id> <izoh>`"
            try:
                target_chat_id = int(parts[2].strip())
            except ValueError:
                return "❌ `<chat_id>` raqam bo'lishi kerak."
            note_text = parts[3].strip()
            await self.db.set_chat_notes(target_chat_id, None if note_text.lower() == "clear" else note_text)
            return f"🗒 Chat `{target_chat_id}` uchun izoh yangilandi."

        if subcommand == "cleanup":
            deleted_msgs = await self.db.prune_all_histories()
            deleted_files = self._purge_temp_dir()
            await self.db.vacuum()
            stats = await self.db.get_stats()
            return (
                "🧹 **Tozalash bajarildi:**\n"
                f"• O'chirilgan eski xabarlar: {deleted_msgs}\n"
                f"• O'chirilgan vaqtinchalik fayllar: {deleted_files}\n"
                f"• Baza hajmi: {format_bytes(stats.db_size_bytes)}"
            )

        if subcommand == "status":
            stats = await self.db.get_stats()
            auto_reply = (await self.db.get_setting("auto_reply")) or (
                "on" if self.settings.auto_reply_enabled else "off"
            )
            voice_mode = await self._get_voice_mode()
            away_reason = (await self.db.get_setting("away_reason")) or "Belgilanmagan"
            return (
                "📊 **Jarvis holati:**\n"
                f"• Avto-javob: **{auto_reply}**\n"
                f"• Ovozli javob rejimi: **{voice_mode}**\n"
                f"• Bandlik sababi: {away_reason}\n"
                f"• Saqlangan chatlar: {stats.chats_count}\n"
                f"• Saqlangan xabarlar: {stats.messages_count}\n"
                f"• Faol topshiriqlar: {stats.pending_tasks_count}\n"
                f"• Baza ({stats.backend}) hajmi: **{format_bytes(stats.db_size_bytes)}**"
            )

        return f"❓ Noma'lum buyruq: `{subcommand}`.\n\n{HELP_TEXT}"
