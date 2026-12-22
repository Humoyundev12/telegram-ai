# 🤖 Jarvis — Telegram Shaxsiy AI Yordamchi (Userbot)

Shaxsiy Telegram akkauntingiz nomidan kelgan **matnli va ovozli xabarlarga** avtomatik javob beruvchi, barcha chat tarixi, topshiriqlar va Telegram sessiyasini **Neon PostgreSQL** (yoki lokal **SQLite**) ma'lumotlar bazasida saqlovchi yordamchi dastur.

## Imkoniyatlari

- **Shaxsiy yordamchi (Userbot)**: Telethon orqali `TELEGRAM_API_ID` va `TELEGRAM_API_HASH` bilan ishlaydi.
- **Ovozli xabarlarni tushunish va ovoz bilan javob berish**:
  - Kiruvchi ovozli xabarlarni (`voice`, `audio`, `video_note`) **Google Gemini API (`gemini-3.5-flash-lite`)** (yoki muqobil Groq Whisper) orqali matnga aylantiradi.
  - Suhbatdosh tilini (O'zbek, Rus, Ingliz) avtomatik aniqlab, **Edge-TTS** orqali bepul `OGG/Opus` Telegram ovozli xabari ko'rinishida javob qaytaradi.
- **Joyni tejaydigan bulutli baza (Neon PostgreSQL)**:
  - `DATABASE_URL` ko'rsatilganda barcha ma'lumotlar (chatlar, tarix, topshiriqlar, sozlamalar va Telegram sessiyasi `StringSession` shaklida) to'g'ridan-to'g'ri PostgreSQL bazasida saqlanadi.
  - Vaqtinchalik audio fayllar javob yuborilishi bilan darhol o'chiriladi.
- **Saved Messages orqali boshqaruv**:
  - `!jarvis status` — holat va baza hajmi
  - `!jarvis on` / `!jarvis off` — avto-javobni yoqish/o'chirish
  - `!jarvis voice mirror|always|text` — ovozli javob rejimi
  - `!jarvis away <sabab>` / `!jarvis away clear` — bandlik sababi
  - `!jarvis tasks` / `!jarvis done <id>` — topshiriqlar ro'yxati
  - `!jarvis chat on|off|reset <chat_id>` — alohida chat uchun qoida
  - `!jarvis note <chat_id> <izoh>` — kontakt haqida eslatma
  - `!jarvis cleanup` — eski tarixni tozalash va vaqtinchalik fayllarni o'chirish

## Ishga tushirish

`.env` fayli sozlangandan keyin:

```powershell
.\.venv\Scripts\python.exe main.py
```

Birinchi marta ishga tushganda Telegram telefon raqamingiz va kelgan tasdiqlash kodini kiritasiz — shundan keyin sessiya avtomatik ravishda PostgreSQL bazasiga saqlanadi.

## Testlarni tekshirish

```powershell
.\.venv\Scripts\pytest.exe -v
```
