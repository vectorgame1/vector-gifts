import asyncio
import logging
import os

from dotenv import load_dotenv

load_dotenv()

import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import BOT_TOKEN, DB_PATH, ADMIN_IDS
from i18n import LANGUAGES, TEXTS, detect_language
from ai_client import AIConfigurationError, generate_reply

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexora")
dp = Dispatcher()


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                language TEXT NOT NULL DEFAULT 'ru',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.commit()


async def save_user(user, language: str | None = None) -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT language FROM users WHERE telegram_id = ?",
            (user.id,),
        )
        row = await cursor.fetchone()
        selected = language or (row[0] if row else detect_language(user.language_code))
        await db.execute(
            """INSERT INTO users (telegram_id, username, first_name, language)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(telegram_id) DO UPDATE SET
                 username=excluded.username,
                 first_name=excluded.first_name,
                 language=excluded.language""",
            (user.id, user.username, user.first_name, selected),
        )
        await db.commit()
    return selected


async def get_language(user_id: int) -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT language FROM users WHERE telegram_id = ?", (user_id,)
        )
        row = await cursor.fetchone()
    return row[0] if row else "ru"


def main_keyboard(lang: str) -> InlineKeyboardMarkup:
    t = TEXTS[lang]
    kb = InlineKeyboardBuilder()
    kb.button(text=t["chat"], callback_data="menu:chat")
    kb.button(text=t["images"], callback_data="menu:images")
    kb.button(text=t["writer"], callback_data="menu:writer")
    kb.button(text=t["profile"], callback_data="menu:profile")
    kb.button(text=t["language"], callback_data="menu:language")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def language_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code, label in LANGUAGES.items():
        kb.button(text=label, callback_data=f"lang:{code}")
    kb.adjust(2, 2)
    return kb.as_markup()


@dp.message(CommandStart())
async def start(message: Message):
    lang = await save_user(message.from_user)
    t = TEXTS[lang]
    await message.answer(
        t["welcome"].format(name=message.from_user.first_name or "friend"),
        reply_markup=main_keyboard(lang),
    )


@dp.message(Command("language"))
async def language_command(message: Message):
    lang = await save_user(message.from_user)
    await message.answer(TEXTS[lang]["choose_language"], reply_markup=language_keyboard())


@dp.callback_query(F.data.startswith("lang:"))
async def change_language(callback: CallbackQuery):
    lang = callback.data.split(":", 1)[1]
    if lang not in TEXTS:
        await callback.answer("Unknown language", show_alert=True)
        return
    await save_user(callback.from_user, lang)
    t = TEXTS[lang]
    await callback.message.edit_text(t["language_saved"], reply_markup=main_keyboard(lang))
    await callback.answer()


@dp.callback_query(F.data.startswith("menu:"))
async def menu_action(callback: CallbackQuery):
    lang = await get_language(callback.from_user.id)
    t = TEXTS[lang]
    action = callback.data.split(":", 1)[1]
    messages = {
        "chat": t["chat_info"],
        "images": t["images_info"],
        "writer": t["writer_info"],
        "profile": t["profile_info"].format(user_id=callback.from_user.id),
        "language": t["choose_language"],
    }
    if action == "language":
        await callback.message.edit_text(messages[action], reply_markup=language_keyboard())
    else:
        await callback.message.answer(messages.get(action, t["unknown"]))
    await callback.answer()


@dp.message(Command("admin"))
async def admin_command(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute("SELECT COUNT(*) FROM users")
        count = (await cursor.fetchone())[0]
    lang = await get_language(message.from_user.id)
    await message.answer(TEXTS[lang]["admin_stats"].format(users=count))


@dp.message()
async def chat_fallback(message: Message):
    if not message.text:
        return
    lang = await get_language(message.from_user.id)
    t = TEXTS[lang]
    waiting = await message.answer("⏳")
    try:
        answer = await generate_reply(message.from_user.id, message.text)
        await waiting.edit_text(answer)
    except AIConfigurationError:
        await waiting.edit_text(t["ai_not_connected"])
    except Exception:
        log.exception("AI request failed")
        error_text = {
            "ru": "Не удалось получить ответ от ИИ. Попробуй немного позже.",
            "be": "Не ўдалося атрымаць адказ ад ІІ. Паспрабуй пазней.",
            "en": "The AI service could not respond. Please try again later.",
            "pl": "Nie udało się uzyskać odpowiedzi AI. Spróbuj ponownie później.",
        }
        await waiting.edit_text(error_text[lang])

async def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Set it in the environment.")
    await init_db()
    bot = Bot(BOT_TOKEN)
    await bot.delete_webhook(drop_pending_updates=True)
    log.info("NEXORA AI is starting")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
