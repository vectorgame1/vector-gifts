import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from urllib.parse import parse_qsl, urlsplit

import aiohttp
import aiosqlite
from aiogram import BaseMiddleware
from aiogram.types import KeyboardButton, ReplyKeyboardMarkup, WebAppInfo
from aiohttp import web

from config import BOT_TOKEN, DB_PATH

log = logging.getLogger("nexora.verification")
TURNSTILE_SITE_KEY = os.getenv("TURNSTILE_SITE_KEY", "").strip()
TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY", "").strip()
PUBLIC_URL = os.getenv("RENDER_EXTERNAL_URL", "https://nexora-ai-3628.onrender.com").rstrip("/")
MINIAPP_URL = os.getenv("MINIAPP_URL", os.getenv("NEXORA_MINIAPP_URL", f"{PUBLIC_URL}/miniapp")).strip()


def verification_enabled() -> bool:
    return bool(BOT_TOKEN and TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY and MINIAPP_URL)


def verification_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[
            KeyboardButton(
                text="🛡 Пройти проверку",
                web_app=WebAppInfo(url=MINIAPP_URL),
            )
        ]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def verification_prompt(lang: str = "ru") -> str:
    messages = {
        "ru": "🛡 <b>Проверка NEXORA AI</b>\n\nПеред первым использованием пройди короткую проверку, чтобы подтвердить, что ты не автоматический бот. Нажми кнопку ниже.",
        "be": "🛡 <b>Праверка NEXORA AI</b>\n\nПерад выкарыстаннем прайдзі кароткую праверку. Націсні кнопку ніжэй.",
        "en": "🛡 <b>NEXORA AI verification</b>\n\nComplete a quick check before using the bot. Tap the button below.",
        "pl": "🛡 <b>Weryfikacja NEXORA AI</b>\n\nPrzed użyciem przejdź krótką kontrolę. Kliknij przycisk poniżej.",
    }
    return messages.get(lang, messages["ru"])


async def is_user_verified(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT verified FROM users WHERE telegram_id=?",
            (user_id,),
        )
        row = await cursor.fetchone()
    return bool(row and row[0])


class VerificationMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user is None or not verification_enabled():
            return await handler(event, data)
        if getattr(event, "text", None) and event.text.startswith("/start"):
            return await handler(event, data)
        if await is_user_verified(user.id):
            return await handler(event, data)
        prompt = verification_prompt("ru")
        if hasattr(event, "answer") and event.__class__.__name__ == "Message":
            await event.answer(prompt, reply_markup=verification_keyboard(), parse_mode="HTML")
        else:
            try:
                await event.answer("Сначала пройди проверку NEXORA AI.", show_alert=True)
            except Exception:
                pass
            message = getattr(event, "message", None)
            if message:
                await message.answer(prompt, reply_markup=verification_keyboard(), parse_mode="HTML")
        return None


def _validate_telegram_init_data(init_data: str) -> int:
    if not BOT_TOKEN or not init_data or len(init_data) > 8192:
        raise ValueError("Missing Telegram Mini App data")
    values = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = values.pop("hash", "")
    if not received_hash:
        raise ValueError("Missing Telegram signature")
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(values.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    expected_hash = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_hash, received_hash):
        raise ValueError("Invalid Telegram signature")
    try:
        auth_date = int(values.get("auth_date", "0"))
        user_data = json.loads(values.get("user", "{}"))
        user_id = int(user_data["id"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise ValueError("Invalid Telegram user data")
    now = int(time.time())
    if auth_date > now + 30 or now - auth_date > 600:
        raise ValueError("Telegram session expired. Reopen the Mini App.")
    return user_id


