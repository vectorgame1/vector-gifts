import ast
import asyncio
import logging
import io
import json
import math
import operator
import re
import secrets
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv

load_dotenv()

import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    PreCheckoutQuery,
    LabeledPrice,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
    KeyboardButton,
    BufferedInputFile,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import (
    BOT_TOKEN, DB_PATH, ADMIN_IDS,
    PRO_PRICE_STARS, SUPPORT_USERNAME,
)
from i18n import LANGUAGES, TEXTS, detect_language
from verification import VerificationMiddleware, verification_enabled, is_user_verified, verification_keyboard, verification_prompt
from ai_client import (
    AIConfigurationError, generate_reply, is_ai_configured, clear_history,
    analyze_image, transcribe_audio, generate_image,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexora")
dp = Dispatcher()
if verification_enabled():
    dp.message.middleware(VerificationMiddleware())
    dp.callback_query.middleware(VerificationMiddleware())

PLAN_LIMITS = {"free": 20, "plus": 100, "pro": 300}
PLAN_LABELS = {"free": "FREE", "plus": "PLUS", "pro": "PRO"}
FREE_DAILY_IMAGES = 2
PRO_DAILY_IMAGES = 5
PRO_DAILY_SLIDES = 3
PLAN_DAYS = 30
CURRENCY = "XTR"

BILLING_TEXT = {
    "ru": {
        "plans": "💎 <b>NEXORA PREMIUM</b>\n\nFREE — 20 AI-запросов в день.\nPRO — 300 AI-запросов в день + изображения и презентации.\n\nPRO действует 30 дней, без автопродления.",
        "profile": "👤 <b>Твой профиль</b>\nID: <code>{user_id}</code>\nТариф: <b>{plan}</b>\nИспользовано сегодня: {used}/{limit}\nДействует до: {expires}",
        "buy": "Оплатить {plan} за {price} ⭐",
        "unavailable": "Покупка этого тарифа пока не настроена.",
        "paid": "✅ Оплата получена! Тариф {plan} активирован до {expires}.",
        "limit": "На сегодня лимит AI-запросов исчерпан. Выбери тариф с большим лимитом.",
        "support": "По вопросам платежей напиши: {support}",
        "terms": "NEXORA AI предоставляет цифровые AI-функции. Оплата тарифов проводится внутри Telegram в Stars (XTR). PRO действует 30 дней с момента подтверждения платежа и не продлеваются автоматически. Для вопросов по оплате используй /paysupport. Запросы к AI могут обрабатываться сторонним AI-провайдером.",
        "chat_mode": "💬 Режим AI Chat включён. Напиши сообщение.",
        "writer_mode": "✍️ Режим AI Writer включён. Напиши, какой текст нужно создать или отредактировать.",
        "images_unavailable": "🖼 🖼 Бесплатно доступно 2 изображения в день! Отправь: /image описание картинки.",
        "new_chat": "Контекст текущего диалога очищен.",
        "ai_off": "Cloudflare Workers AI пока не настроен. Проверь CLOUDFLARE_ACCOUNT_ID и CLOUDFLARE_API_TOKEN в Render.",
        "checkout_error": "Не удалось подтвердить заказ. Попробуй создать новый счёт.",
    },
    "be": {
        "plans": "💎 <b>NEXORA PREMIUM</b>\n\nFREE — 20 AI-запытаў у дзень.\nPRO — 300 запытаў у дзень + выявы і прэзентацыі.\n\nPRO дзейнічае 30 дзён без аўтападаўжэння.",
        "profile": "👤 <b>Твой профіль</b>\nID: <code>{user_id}</code>\nТарыф: <b>{plan}</b>\nСёння выкарыстана: {used}/{limit}\nДзейнічае да: {expires}",
        "buy": "Аплаціць {plan} за {price} ⭐",
        "unavailable": "Купля гэтага тарыфу пакуль не наладжана.",
        "paid": "✅ Аплата атрымана! Тарыф {plan} актыўны да {expires}.",
        "limit": "Дзённы ліміт AI-запытаў вычарпаны. Абяры іншы тарыф.",
        "support": "Пытанні па аплаце: {support}",
        "terms": "NEXORA AI прадастаўляе лічбавыя AI-функцыі. Аплата праводзіцца ў Telegram Stars (XTR). PRO дзейнічае 30 дзён і не падаўжаюцца аўтаматычна. Падтрымка: /paysupport.",
        "chat_mode": "💬 Рэжым AI Chat уключаны. Напішы паведамленне.",
        "writer_mode": "✍️ Рэжым AI Writer уключаны. Напішы, які тэкст стварыць або адрэдагаваць.",
        "images_unavailable": "🖼 Генерацыя выяў пакуль не падключана.",
        "new_chat": "Кантэкст дыялогу ачышчаны.",
        "ai_off": "AI-правайдар пакуль не наладжаны.",
        "checkout_error": "Не атрымалася пацвердзіць заказ. Ствары новы рахунак.",
    },
    "en": {
        "plans": "💎 <b>NEXORA PREMIUM</b>\n\nFREE — 20 AI requests per day.\nPRO — 300 AI requests per day + images and slides.\n\nPRO lasts 30 days and does not auto-renew.",
        "profile": "👤 <b>Your profile</b>\nID: <code>{user_id}</code>\nPlan: <b>{plan}</b>\nUsed today: {used}/{limit}\nExpires: {expires}",
        "buy": "Buy {plan} for {price} ⭐",
        "unavailable": "This plan is not available yet.",
        "paid": "✅ Payment received! {plan} is active until {expires}.",
        "limit": "Your daily AI request limit is reached. Choose a plan with a higher limit.",
        "support": "For payment support, contact: {support}",
        "terms": "NEXORA AI provides digital AI features. Plan payments are processed inside Telegram in Stars (XTR). PRO lasts 30 days from confirmed payment and do not renew automatically. For payment issues use /paysupport. AI requests may be processed by a third-party AI provider.",
        "chat_mode": "💬 AI Chat mode is on. Send a message.",
        "writer_mode": "✍️ AI Writer mode is on. Tell me what to write or edit.",
        "images_unavailable": "🖼 🖼 2 free images per day! Send: /image describe your image.",
        "new_chat": "The current conversation context has been cleared.",
        "ai_off": "The AI provider is not configured. The operator must add AI_API_KEY to environment variables.",
        "checkout_error": "The order could not be verified. Please create a new invoice.",
    },
    "pl": {
        "plans": "💎 <b>NEXORA PREMIUM</b>\n\nFREE — 20 zapytań AI dziennie.\nPRO — 300 zapytań AI dziennie + obrazy i prezentacje.\n\nPRO trwa 30 dni i nie odnawia się automatycznie.",
        "profile": "👤 <b>Twój profil</b>\nID: <code>{user_id}</code>\nPlan: <b>{plan}</b>\nDziś użyto: {used}/{limit}\nWygasa: {expires}",
        "buy": "Kup {plan} za {price} ⭐",
        "unavailable": "Ten plan nie jest jeszcze skonfigurowany.",
        "paid": "✅ Płatność otrzymana! Plan {plan} jest aktywny do {expires}.",
        "limit": "Dzienny limit zapytań AI został osiągnięty. Wybierz wyższy plan.",
        "support": "Pomoc dotycząca płatności: {support}",
        "terms": "NEXORA AI udostępnia cyfrowe funkcje AI. Płatności są realizowane w Telegram Stars (XTR). PRO działa przez 30 dni i nie odnawiają się automatycznie. Pomoc: /paysupport.",
        "chat_mode": "💬 Włączono tryb AI Chat. Napisz wiadomość.",
        "writer_mode": "✍️ Włączono AI Writer. Napisz, jaki tekst utworzyć lub poprawić.",
        "images_unavailable": "🖼 🖼 2 darmowe obrazy dziennie! Wyślij: /image opisz obraz.",
        "new_chat": "Kontekst rozmowy został wyczyszczony.",
        "ai_off": "Cloudflare Workers AI nie jest skonfigurowany. Sprawdź CLOUDFLARE_ACCOUNT_ID i CLOUDFLARE_API_TOKEN w Render.",
        "checkout_error": "Nie udało się zweryfikować zamówienia. Utwórz nową fakturę.",
    },
}


def tr(lang: str, key: str, **kwargs) -> str:
    template = BILLING_TEXT.get(lang, BILLING_TEXT["ru"]).get(key, BILLING_TEXT["ru"][key])
    return template.format(**kwargs)


def split_telegram_text(text: str, limit: int = 3900) -> list[str]:
    """Split long plain-text answers into Telegram-safe messages."""
    text = (text or "").strip()
    chunks = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = text.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        chunks.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        chunks.append(text)
    return chunks


async def deliver_long_answer(message: Message, waiting: Message, text: str) -> None:
    chunks = split_telegram_text(text)
    if not chunks:
        raise RuntimeError("AI returned an empty answer")
    await waiting.edit_text(chunks[0])
    for chunk in chunks[1:]:
        await message.answer(chunk)


def main_keyboard(lang: str) -> ReplyKeyboardMarkup:
    t = TEXTS[lang]
    rows = [
        [KeyboardButton(text=t["chat"]), KeyboardButton(text=t["images"])],
        [KeyboardButton(text=t["writer"]), KeyboardButton(text="Slides")],
        [KeyboardButton(text=t["profile"]), KeyboardButton(text="Premium")],
        [KeyboardButton(text=t["language"]), KeyboardButton(text=t["rules"])],
        [KeyboardButton(text=t["support"])],
    ]
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выбери раздел NEXORA AI…",
    )


def language_keyboard() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code, label in LANGUAGES.items():
        kb.button(text=label, callback_data=f"lang:{code}")
    kb.adjust(2, 2)
    return kb.as_markup()


def plans_keyboard(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    price = PRO_PRICE_STARS
    if price > 0:
        kb.button(text=tr(lang, "buy", plan="PRO", price=price), callback_data="buy:pro")
    else:
        kb.button(text="PRO · скоро", callback_data="buy:pro")
    kb.button(text="⬅️ Menu", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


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
        columns_cursor = await db.execute("PRAGMA table_info(users)")
        columns = {row[1] for row in await columns_cursor.fetchall()}
        migrations = {
            "plan": "ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'free'",
            "plan_expires_at": "ALTER TABLE users ADD COLUMN plan_expires_at TEXT",
            "ai_mode": "ALTER TABLE users ADD COLUMN ai_mode TEXT NOT NULL DEFAULT 'chat'",
            "daily_requests": "ALTER TABLE users ADD COLUMN daily_requests INTEGER NOT NULL DEFAULT 0",
            "usage_date": "ALTER TABLE users ADD COLUMN usage_date TEXT",
            "daily_images": "ALTER TABLE users ADD COLUMN daily_images INTEGER NOT NULL DEFAULT 0",
            "daily_slides": "ALTER TABLE users ADD COLUMN daily_slides INTEGER NOT NULL DEFAULT 0",
            "verified": "ALTER TABLE users ADD COLUMN verified INTEGER NOT NULL DEFAULT 0",
            "mood_enabled": "ALTER TABLE users ADD COLUMN mood_enabled INTEGER NOT NULL DEFAULT 1",
        }
        for column, sql in migrations.items():
            if column not in columns:
                await db.execute(sql)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                mode TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_history_user_mode "
            "ON chat_history(telegram_id, mode, id)"
        )
        await db.execute("""
            CREATE TABLE IF NOT EXISTS mood_stickers (
                telegram_id INTEGER NOT NULL,
                mood TEXT NOT NULL,
                file_id TEXT NOT NULL,
                PRIMARY KEY (telegram_id, mood, file_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS mood_pending (
                telegram_id INTEGER PRIMARY KEY,
                mood TEXT NOT NULL
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS payment_orders (
                payload TEXT PRIMARY KEY,
                telegram_id INTEGER NOT NULL,
                plan TEXT NOT NULL,
                amount INTEGER NOT NULL,
                currency TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                telegram_charge_id TEXT PRIMARY KEY,
                payload TEXT NOT NULL UNIQUE,
                telegram_id INTEGER NOT NULL,
                amount INTEGER NOT NULL,
                currency TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_orders_user ON payment_orders(telegram_id)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_payments_user ON payments(telegram_id)")
        await db.commit()


async def save_user(user, language: str | None = None) -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT language FROM users WHERE telegram_id = ?", (user.id,)
        )
        row = await cursor.fetchone()
        selected = language or (row[0] if row else detect_language(user.language_code))
        await db.execute(
            """INSERT INTO users (telegram_id, username, first_name, language)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(telegram_id) DO UPDATE SET
                 username=excluded.username,
                 first_name=excluded.first_name,
                 language=CASE WHEN ? IS NULL THEN users.language ELSE excluded.language END""",
            (user.id, user.username, user.first_name, selected, language),
        )
        await db.commit()
    return selected


async def get_user(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM users WHERE telegram_id = ?", (user_id,))
        return await cursor.fetchone()


async def get_language(user_id: int) -> str:
    row = await get_user(user_id)
    return row["language"] if row else "ru"


async def get_active_plan(row) -> tuple[str, str]:
    plan = row["plan"] or "free"
    expires = row["plan_expires_at"]
    if plan != "free":
        try:
            expiry = datetime.fromisoformat(expires) if expires else None
        except ValueError:
            expiry = None
        if expiry is None or expiry <= datetime.now(timezone.utc):
            async with aiosqlite.connect(DB_PATH) as db:
                await db.execute(
                    "UPDATE users SET plan='free', plan_expires_at=NULL WHERE telegram_id=?",
                    (row["telegram_id"],),
                )
                await db.commit()
            return "free", "—"
        return plan, expiry.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return "free", "—"


async def build_profile_text(user_id: int, lang: str) -> str:
    row = await get_user(user_id)
    if row is None:
        return "Профиль пока не найден. Отправь /start."
    plan, expires = await get_active_plan(row)
    today = datetime.now(timezone.utc).date().isoformat()
    used = row["daily_requests"] if row["usage_date"] == today else 0
    unlimited = user_id in ADMIN_IDS
    cap = PLAN_LIMITS[plan]
    ratio = min(1.0, used / cap) if cap else 0
    filled = 10 if unlimited else min(10, int(ratio * 10))
    bar = "█" * filled + "░" * (10 - filled)
    quota = f"{used} / ∞" if unlimited else f"{used} / {cap}"
    note = "Лимит запросов не ограничен" if unlimited else f"Использовано {int(ratio * 100)}% дневного лимита"
    plan_display = "Безлимит" if unlimited else PLAN_LABELS[plan]
    labels = {
        "ru": ("ТВОЙ ПРОФИЛЬ", "Пользователь NEXORA AI", "ТАРИФ", "AI-ЗАПРОСЫ СЕГОДНЯ", "ПОДПИСКА ДО", "Аккаунт активен"),
        "be": ("ТВОЙ ПРОФІЛЬ", "Карыстальнік NEXORA AI", "ТАРЫФ", "AI-ЗАПЫТЫ СЁННЯ", "ПАДПІСКА ДА", "Уліковы запіс актыўны"),
        "en": ("YOUR PROFILE", "NEXORA AI user", "PLAN", "AI REQUESTS TODAY", "PLAN EXPIRES", "Account active"),
        "pl": ("TWÓJ PROFIL", "Użytkownik NEXORA AI", "PLAN", "ZAPYTANIA AI DZISIAJ", "PLAN DO", "Konto aktywne"),
    }
    title, subtitle, plan_label, usage_label, expiry_label, status = labels.get(lang, labels["ru"])
    return (
        f"✦ <b>N E X O R A   A I</b>\n"
        f"<b>{title}</b>\n"
        f"<i>{subtitle}</i>\n\n"
        f"┌ <b>ID</b>  <code>{user_id}</code>\n"
        f"├ <b>{plan_label}</b>  <b>{plan_display}</b>\n"
        f"└ <b>СТАТУС</b>  {status}\n\n"
        f"📊 <b>{usage_label}</b>\n"
        f"<code>{bar}</code>\n"
        f"<b>{quota}</b>\n"
        f"<i>{note}</i>\n\n"
        f"◷ <b>{expiry_label}</b>\n"
        f"<code>{expires}</code>"
    )


async def consume_request(user_id: int):
    today = datetime.now(timezone.utc).date().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            "SELECT plan, plan_expires_at, daily_requests, usage_date FROM users WHERE telegram_id=?",
            (user_id,),
        )
        row = await cursor.fetchone()
        if user_id in ADMIN_IDS:
            await db.commit()
            return True, "admin", 0, 0
        if not row:
            await db.rollback()
            return False, "free", 0, PLAN_LIMITS["free"]
        plan, expiry_raw, used, usage_date = row
        if plan != "free":
            try:
                expiry = datetime.fromisoformat(expiry_raw) if expiry_raw else None
            except ValueError:
                expiry = None
            if expiry is None or expiry <= datetime.now(timezone.utc):
                plan = "free"
                await db.execute(
                    "UPDATE users SET plan='free', plan_expires_at=NULL WHERE telegram_id=?",
                    (user_id,),
                )
        if usage_date != today:
            used = 0
        limit = PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])
        if used >= limit:
            await db.commit()
            return False, plan, used, limit
        used += 1
        await db.execute(
            "UPDATE users SET daily_requests=?, usage_date=? WHERE telegram_id=?",
            (used, today, user_id),
        )
        await db.commit()
        return True, plan, used, limit


async def consume_pro_feature(user_id: int, feature: str):
    if feature not in {"images", "slides"}:
        return False, "unknown"
    today = datetime.now(timezone.utc).date().isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            "SELECT plan, plan_expires_at, usage_date, daily_images, daily_slides "
            "FROM users WHERE telegram_id=?",
            (user_id,),
        )
        row = await cursor.fetchone()
        if user_id in ADMIN_IDS:
            await db.commit()
            return True, "admin"
        if not row:
            await db.rollback()
            return False, "free"
        plan, expiry_raw, usage_date, images_used, slides_used = row
        active_pro = False
        if plan == "pro":
            try:
                expiry = datetime.fromisoformat(expiry_raw) if expiry_raw else None
                active_pro = bool(expiry and expiry > datetime.now(timezone.utc))
            except ValueError:
                active_pro = False
        if plan == "pro" and not active_pro:
            plan = "free"
            await db.execute(
                "UPDATE users SET plan='free', plan_expires_at=NULL WHERE telegram_id=?",
                (user_id,),
            )
        if feature == "slides" and not active_pro:
            await db.commit()
            return False, "free"
        limit = (
            (PRO_DAILY_IMAGES if active_pro else FREE_DAILY_IMAGES)
            if feature == "images" else PRO_DAILY_SLIDES
        )
        used = images_used if feature == "images" else slides_used
        if usage_date != today:
            used = 0
            images_used = 0
            slides_used = 0
        if used >= limit:
            await db.commit()
            return False, "limit"
        if feature == "images":
            images_used += 1
        else:
            slides_used += 1
        await db.execute(
            "UPDATE users SET daily_requests=CASE WHEN usage_date IS NULL OR usage_date!=? THEN 0 ELSE daily_requests END, "
            "daily_images=?, daily_slides=?, usage_date=? WHERE telegram_id=?",
            (today, images_used, slides_used, today, user_id),
        )
        await db.commit()
        return True, "pro" if active_pro else "free"


async def refund_pro_feature(user_id: int, feature: str) -> None:
    """Restore a daily feature allowance when generation fails."""
    if user_id in ADMIN_IDS or feature not in {"images", "slides"}:
        return
    today = datetime.now(timezone.utc).date().isoformat()
    column = "daily_images" if feature == "images" else "daily_slides"
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            f"UPDATE users SET {column}=MAX(0, {column}-1) "
            "WHERE telegram_id=? AND usage_date=?",
            (user_id, today),
        )
        await db.commit()


async def create_invoice(bot: Bot, user_id: int, plan: str, lang: str):
    if plan != "pro":
        return False
    price = PRO_PRICE_STARS
    if price <= 0:
        return False
    payload = f"nexora:{plan}:{user_id}:{secrets.token_hex(8)}"
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO payment_orders(payload, telegram_id, plan, amount, currency) VALUES (?, ?, ?, ?, ?)",
            (payload, user_id, plan, price, CURRENCY),
        )
        await db.commit()
    try:
        await bot.send_invoice(
            chat_id=user_id,
            title=f"NEXORA AI {PLAN_LABELS[plan]} · 30 days",
            description=f"{PLAN_LABELS[plan]} plan: {PLAN_LIMITS[plan]} AI requests per day for 30 days.",
            payload=payload,
            provider_token="",
            currency=CURRENCY,
            prices=[LabeledPrice(label=f"NEXORA {PLAN_LABELS[plan]} · 30 days", amount=price)],
        )
        return True
    except Exception:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("DELETE FROM payment_orders WHERE payload=? AND status='pending'", (payload,))
            await db.commit()
        raise


START_TEXT = {
    "ru": (
        "✨ <b>NEXORA AI</b>\n"
        "Твой быстрый ИИ-помощник на каждый день.\n\n"
        "💬 <b>AI Chat</b> — ответы на вопросы и помощь с учёбой.\n"
        "✍️ <b>AI Writer</b> — тексты, идеи и переводы.\n"
        "🖼 <b>Изображения</b> — создание картинок по описанию.\n"
        "📊 <b>Презентации</b> — подготовка PowerPoint.\n"
        "🧠 <b>Контекст диалога</b> — NEXORA помнит последние сообщения.\n\n"
        "Выбери нужный раздел в меню или просто напиши сообщение.\n"
        "Новый диалог: /newchat · Команды: /help"
    ),
    "be": (
        "✨ <b>NEXORA AI</b>\n"
        "Твой хуткі ІІ-памочнік на кожны дзень.\n\n"
        "💬 <b>AI Chat</b> — адказы і дапамога з вучобай.\n"
        "✍️ <b>AI Writer</b> — тэксты, ідэі і пераклады.\n"
        "🖼 <b>Выявы</b> — стварэнне малюнкаў па апісанні.\n"
        "📊 <b>Прэзентацыі</b> — падрыхтоўка PowerPoint.\n"
        "🧠 <b>Кантэкст дыялогу</b> — NEXORA памятае апошнія паведамленні.\n\n"
        "Абяры раздзел у меню або проста напішы паведамленне.\n"
        "Новы дыялог: /newchat · Каманды: /help"
    ),
    "en": (
        "✨ <b>NEXORA AI</b>\n"
        "Your fast everyday AI assistant.\n\n"
        "💬 <b>AI Chat</b> — answers, explanations and study help.\n"
        "✍️ <b>AI Writer</b> — writing, ideas and translation.\n"
        "🖼 <b>Images</b> — create pictures from a description.\n"
        "📊 <b>Presentations</b> — build PowerPoint slides.\n"
        "🧠 <b>Conversation context</b> — NEXORA remembers recent messages.\n\n"
        "Choose a section below or simply send a message.\n"
        "New chat: /newchat · Commands: /help"
    ),
    "pl": (
        "✨ <b>NEXORA AI</b>\n"
        "Twój szybki asystent AI na co dzień.\n\n"
        "💬 <b>AI Chat</b> — odpowiedzi i pomoc w nauce.\n"
        "✍️ <b>AI Writer</b> — teksty, pomysły i tłumaczenia.\n"
        "🖼 <b>Obrazy</b> — tworzenie grafik z opisu.\n"
        "📊 <b>Prezentacje</b> — przygotowanie slajdów PowerPoint.\n"
        "🧠 <b>Kontekst rozmowy</b> — NEXORA pamięta ostatnie wiadomości.\n\n"
        "Wybierz sekcję w menu lub po prostu napisz wiadomość.\n"
        "Nowy czat: /newchat · Komendy: /help"
    ),
}


def welcome_text(lang: str) -> str:
    return START_TEXT.get(lang, START_TEXT["ru"])


@dp.message(CommandStart())
async def start(message: Message):
    lang = await save_user(message.from_user)
    if verification_enabled() and not await is_user_verified(message.from_user.id):
        await message.answer(
            verification_prompt(lang),
            reply_markup=verification_keyboard(),
            parse_mode="HTML",
        )
        return
    await message.answer(welcome_text(lang), reply_markup=main_keyboard(lang), parse_mode="HTML")


@dp.message(F.web_app_data)
async def miniapp_verification_complete(message: Message):
    if not verification_enabled() or not await is_user_verified(message.from_user.id):
        await message.answer("Проверка не подтверждена. Используй /start и повтори попытку.")
        return
    lang = await get_language(message.from_user.id)
    welcome = welcome_text(lang)
    await message.answer(
        "✅ <b>Проверка пройдена!</b>\n\n" + welcome,
        reply_markup=main_keyboard(lang),
        parse_mode="HTML",
    )


@dp.message(Command("help"))
async def help_command(message: Message):
    lang = await get_language(message.from_user.id)
    help_texts = {
        "ru": "<b>Команды NEXORA AI</b>\n/start — открыть главное меню\n/newchat — начать новый диалог\n/mood — настройки стикеров\n/mood on — включить автостикеры\n/language — сменить язык\n/image описание — создать изображение\n/slides тема — создать презентацию\n/rules — правила использования\n/support — поддержка\n\nТакже можно просто отправить вопрос или текст.",
        "be": "<b>Каманды NEXORA AI</b>\n/start — галоўнае меню\n/newchat — пачаць новы дыялог\n/mood — налады стыкераў\n/mood on — уключыць аўтастыкеры\n/language — змяніць мову\n/image апісанне — стварыць выяву\n/slides тэма — стварыць прэзентацыю\n/rules — правілы\n/support — падтрымка\n\nМожна проста даслаць пытанне або тэкст.",
        "en": "<b>NEXORA AI commands</b>\n/start — open the main menu\n/newchat — start a new conversation\n/mood — sticker settings\n/mood on — enable automatic stickers\n/language — change language\n/image description — create an image\n/slides topic — create a presentation\n/rules — usage rules\n/support — support\n\nYou can also just send a question or text.",
        "pl": "<b>Polecenia NEXORA AI</b>\n/start — otwórz menu główne\n/newchat — rozpocznij nową rozmowę\n/mood — ustawienia naklejek\n/moodset happy — dodaj naklejkę radości\n/language — zmień język\n/image opis — utwórz obraz\n/slides temat — utwórz prezentację\n/rules — zasady\n/support — pomoc\n\nMożesz też po prostu wysłać pytanie lub tekst.",
    }
    await message.answer(help_texts.get(lang, help_texts["ru"]), parse_mode="HTML")


@dp.message(Command("language"))
async def language_command(message: Message):
    lang = await save_user(message.from_user)
    await message.answer(TEXTS[lang]["choose_language"], reply_markup=language_keyboard())


@dp.message(Command("newchat"))
async def new_chat_command(message: Message):
    await clear_history(message.from_user.id)
    lang = await get_language(message.from_user.id)
    await message.answer(tr(lang, "new_chat"))


MOOD_LABELS = {
    "happy": "радость",
    "thanks": "благодарность",
    "wow": "удивление",
    "confused": "непонимание",
    "sad": "грусть",
    "night": "спокойной ночи",
    "thinking": "размышление",
}


def detect_mood(text: str) -> str | None:
    value = (text or "").casefold()
    keywords = {
        "thanks": ("спасибо", "благодарю", "thanks", "thank you", "dziękuję", "dziekuje", "дзякуй"),
        "night": ("спокойной ночи", "доброй ночи", "good night", "goodnight", "dobranoc", "дабранач"),
        "confused": ("не понял", "не понимаю", "запутался", "confused", "не разумею", "nie rozumiem"),
        "wow": ("ничего себе", "ого", "вау", "wow", "omg", "niesamowite", "нічога сабе"),
        "happy": ("ура", "класс", "супер", "круто", "отлично", "здорово", "great", "awesome", "yay", "świetnie", "выдатна"),
        "sad": ("грустно", "печально", "мне плохо", "sad", "upset", "smutno", "сумна"),
        "thinking": ("хм", "интересно", "подумаю", "hmm", "thinking", "ciekawe"),
    }
    for mood, phrases in keywords.items():
        if any(phrase in value for phrase in phrases):
            return mood
    return None


# Public Telegram sticker sets curated from public sticker directories.
# The Bot API has no global sticker-pack search, so we try known public set names.
PUBLIC_MOOD_PACKS = (
    "FunkyGoose", "MiaBunny", "ColoredCats", "Crocosaurus", "MrCat",
    "LightningBug", "Flame", "MrCroco", "SweetyStrawberry", "TrickyFox",
    "TwisterDog", "Hands4Friends", "UtyaDuck", "HeavensLamby", "CatCatCat",
    "HighFox", "OwledDidi", "TendyTiger", "LongGoose", "WolfAlpha",
    "DonutTheDog", "RedShibaInu", "CutieMadeline", "LadyCat", "YellowBoy",
    "FroggoInLove", "MagicMandrake", "CloudiaSheep", "KangarooFighter",
    "SnappyCrab", "SteampunkJulia", "TidyTieTom", "Memes", "ColorfulMessages",
    "StinkyLove", "BadCupid", "Turtle", "ChappyBunny", "Borzoi",
    "CuteNurse", "Banana", "IceMan", "SpottyGiraffe", "WallyOwl",
    "AsianBunny", "SushiCat", "r2dog2", "Memelandiya", "ale_vid_lol_by_fstikbot",
)
_MOOD_PUBLIC_CACHE: dict[str, list[str]] | None = None
_MOOD_PUBLIC_CACHE_LOCK = asyncio.Lock()


def _sticker_matches_mood(sticker, mood: str) -> bool:
    emoji = (getattr(sticker, "emoji", None) or "").casefold()
    groups = {
        "happy": ("😀", "😃", "😄", "😁", "😆", "😂", "🤣", "😊", "🥰", "😍", "🎉", "👍", "🐰", "🐱"),
        "thanks": ("🙏", "🤝", "💗", "❤️", "🥰", "😊", "👍"),
        "wow": ("😮", "😲", "🤯", "😱", "😍", "✨", "🔥"),
        "confused": ("🤔", "🤨", "😕", "😵", "🧐", "🙃"),
        "sad": ("😢", "😭", "🥺", "😔", "💔", "😿"),
        "night": ("🌙", "🌛", "🌜", "😴", "💤", "⭐", "🌟"),
        "thinking": ("🤔", "🧐", "💭", "😶", "🙄"),
    }
    return any(token in emoji for token in groups.get(mood, ()))


async def _get_public_mood_stickers(bot: Bot, mood: str) -> list[str]:
    global _MOOD_PUBLIC_CACHE
    async with _MOOD_PUBLIC_CACHE_LOCK:
        if _MOOD_PUBLIC_CACHE is None:
            all_ids: list[str] = []
            mood_ids = {key: [] for key in MOOD_LABELS}
            semaphore = asyncio.Semaphore(5)

            async def load_pack(pack_name: str):
                async with semaphore:
                    try:
                        return await bot.get_sticker_set(pack_name)
                    except Exception:
                        # A directory entry may be removed, private, or unavailable to Bot API.
                        log.debug("Public sticker set unavailable: %s", pack_name)
                        return None

            sticker_sets = await asyncio.gather(
                *(load_pack(name) for name in PUBLIC_MOOD_PACKS)
            )
            for sticker_set in sticker_sets:
                if not sticker_set:
                    continue
                for sticker in sticker_set.stickers:
                    file_id = getattr(sticker, "file_id", None)
                    if not file_id:
                        continue
                    all_ids.append(file_id)
                    for category in MOOD_LABELS:
                        if _sticker_matches_mood(sticker, category):
                            mood_ids[category].append(file_id)
            fallback = list(dict.fromkeys(all_ids))
            _MOOD_PUBLIC_CACHE = {
                category: list(dict.fromkeys(ids)) or fallback
                for category, ids in mood_ids.items()
            }
    return _MOOD_PUBLIC_CACHE.get(mood, [])

async def send_mood_sticker(message: Message, bot: Bot, source_text: str) -> None:
    mood = detect_mood(source_text)
    if not mood:
        return
    row = await get_user(message.from_user.id)
    if not row or not row["mood_enabled"]:
        return
    try:
        stickers = await _get_public_mood_stickers(bot, mood)
        if not stickers:
            return
        await bot.send_sticker(
            chat_id=message.chat.id,
            sticker=secrets.choice(stickers),
            reply_to_message_id=message.message_id,
        )
    except Exception:
        log.warning("Automatic public mood sticker could not be sent", exc_info=True)


@dp.message(Command("mood"))
async def mood_command(message: Message):
    await save_user(message.from_user)
    value = (message.text or "").partition(" ")[2].strip().casefold()
    if value in {"on", "вкл", "включить", "yes", "tak"}:
        enabled = 1
    elif value in {"off", "выкл", "выключить", "no", "nie"}:
        enabled = 0
    else:
        row = await get_user(message.from_user.id)
        state = "включены" if row and row["mood_enabled"] else "выключены"
        await message.answer(
            f"🎭 NEXORA Mood: {state}.\n"
            "Включить: /mood on\nВыключить: /mood off"
        )
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET mood_enabled=? WHERE telegram_id=?",
            (enabled, message.from_user.id),
        )
        await db.commit()
    await message.answer("🎭 NEXORA Mood включён!" if enabled else "🎭 NEXORA Mood выключен.")


@dp.message(Command("moodset"))
async def moodset_command(message: Message):
    await save_user(message.from_user)
    key = (message.text or "").partition(" ")[2].strip().casefold()
    aliases = {
        "радость": "happy", "ура": "happy", "happy": "happy",
        "спасибо": "thanks", "благодарность": "thanks", "thanks": "thanks",
        "удивление": "wow", "вау": "wow", "wow": "wow",
        "непонимание": "confused", "confused": "confused",
        "грусть": "sad", "sad": "sad",
        "ночь": "night", "спокойной ночи": "night", "night": "night",
        "размышление": "thinking", "мысли": "thinking", "thinking": "thinking",
    }
    mood = aliases.get(key)
    if not mood:
        await message.answer(
            "Выбери категорию стикера:\n"
            "/moodset happy — радость\n/moodset thanks — благодарность\n"
            "/moodset wow — удивление\n/moodset confused — непонимание\n"
            "/moodset sad — грусть\n/moodset night — спокойной ночи\n"
            "/moodset thinking — размышление\n\n"
            "После команды отправь один стикер — я сохраню его для этой реакции."
        )
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO mood_pending(telegram_id, mood) VALUES (?, ?) "
            "ON CONFLICT(telegram_id) DO UPDATE SET mood=excluded.mood",
            (message.from_user.id, mood),
        )
        await db.commit()
    await message.answer(
        f"Отправь следующим сообщением стикер для реакции «{MOOD_LABELS[mood]}»."
    )


@dp.message(F.sticker)
async def save_mood_sticker(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "SELECT mood FROM mood_pending WHERE telegram_id=?",
            (message.from_user.id,),
        )
        row = await cursor.fetchone()
        if not row:
            return
        mood = row[0]
        await db.execute(
            "INSERT OR IGNORE INTO mood_stickers(telegram_id, mood, file_id) VALUES (?, ?, ?)",
            (message.from_user.id, mood, message.sticker.file_id),
        )
        await db.execute(
            "DELETE FROM mood_pending WHERE telegram_id=?",
            (message.from_user.id,),
        )
        await db.commit()
    await message.answer(
        f"Готово! Стикер сохранён для реакции «{MOOD_LABELS[mood]}» 🎭"
    )


@dp.message(Command("terms"))
async def terms_command(message: Message):
    lang = await get_language(message.from_user.id)
    await message.answer(tr(lang, "terms"))


RULES_TEXT = {
    "ru": "<b>Правила NEXORA AI</b>\n\n1. Используй бота законно и уважительно.\n2. Не отправляй пароли, коды подтверждения, платёжные данные и другую личную информацию.\n3. Не используй сервис для травли, обмана, угроз или создания опасного контента.\n4. Проверяй ответы ИИ: он может ошибаться.\n5. Не загружай материалы, на использование которых у тебя нет прав.\n6. Не пытайся перегружать сервис или обходить ограничения.\n7. Доступность функций и лимиты могут меняться.",
    "be": "<b>Правілы NEXORA AI</b>\n\n1. Карыстайся ботам законна і паважліва.\n2. Не дасылай паролі, коды пацвярджэння і асабістыя даныя.\n3. Не выкарыстоўвай сэрвіс для здзекаў, падману, пагроз або небяспечнага кантэнту.\n4. Правярай адказы ІІ — ён можа памыляцца.\n5. Не загружай матэрыялы, на выкарыстанне якіх не маеш правоў.\n6. Не перагружай сэрвіс і не абыходзь абмежаванні.\n7. Функцыі і ліміты могуць змяняцца.",
    "en": "<b>NEXORA AI Rules</b>\n\n1. Use the bot lawfully and respectfully.\n2. Do not send passwords, verification codes, payment details, or other sensitive personal data.\n3. Do not use the service for harassment, deception, threats, or dangerous content.\n4. Check AI responses; they may be wrong.\n5. Do not upload material you do not have rights to use.\n6. Do not overload the service or bypass limits.\n7. Features and limits may change.",
    "pl": "<b>Zasady NEXORA AI</b>\n\n1. Korzystaj z bota zgodnie z prawem i z szacunkiem.\n2. Nie wysyłaj haseł, kodów weryfikacyjnych, danych płatniczych ani innych danych osobowych.\n3. Nie używaj usługi do nękania, oszustw, gróźb ani niebezpiecznych treści.\n4. Weryfikuj odpowiedzi AI — mogą zawierać błędy.\n5. Nie przesyłaj materiałów, do których nie masz praw.\n6. Nie przeciążaj usługi i nie omijaj limitów.\n7. Funkcje i limity mogą się zmieniać."
}


@dp.message(Command("rules"))
async def rules_command(message: Message):
    lang = await get_language(message.from_user.id)
    await message.answer(RULES_TEXT.get(lang, RULES_TEXT["ru"]), parse_mode="HTML")


@dp.message(Command("support"))
async def support_command(message: Message):
    lang = await get_language(message.from_user.id)
    contact = f"@{SUPPORT_USERNAME}" if SUPPORT_USERNAME else "контакт поддержки пока не настроен. Для вопросов по оплате используй /paysupport."
    labels = {
        "ru": f"<b>Поддержка NEXORA AI</b>\n\nОпиши, что пытался сделать, что произошло и какой текст ошибки появился. Не присылай пароли, коды подтверждения или платёжные данные.\n\n{contact}",
        "be": f"<b>Падтрымка NEXORA AI</b>\n\nАпішы, што ты рабіў і якая памылка з'явілася. Не дасылай паролі і асабістыя даныя.\n\n{contact}",
        "en": f"<b>NEXORA AI Support</b>\n\nDescribe what you tried to do and the error you received. Do not send passwords or payment details.\n\n{contact}",
        "pl": f"<b>Pomoc NEXORA AI</b>\n\nOpisz, co próbowałeś zrobić i jaki błąd się pojawił. Nie wysyłaj haseł ani danych płatniczych.\n\n{contact}",
    }
    await message.answer(labels.get(lang, labels["ru"]), parse_mode="HTML")


@dp.message(Command("paysupport"))
async def paysupport_command(message: Message):
    lang = await get_language(message.from_user.id)
    support = f"@{SUPPORT_USERNAME}" if SUPPORT_USERNAME else "ответьте на это сообщение с описанием проблемы"
    await message.answer(tr(lang, "support", support=support))


@dp.callback_query(F.data.startswith("lang:"))
async def change_language(callback: CallbackQuery):
    lang = callback.data.split(":", 1)[1]
    if lang not in TEXTS:
        await callback.answer("Unknown language", show_alert=True)
        return
    await save_user(callback.from_user, lang)
    t = TEXTS[lang]
    await callback.message.answer(t["language_saved"], reply_markup=main_keyboard(lang))
    await callback.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy_plan(callback: CallbackQuery, bot: Bot):
    plan = callback.data.split(":", 1)[1]
    if plan != "pro":
        await callback.answer("Unknown plan", show_alert=True)
        return
    lang = await get_language(callback.from_user.id)
    price = PRO_PRICE_STARS
    if price <= 0:
        await callback.answer(tr(lang, "unavailable"), show_alert=True)
        return
    try:
        await create_invoice(bot, callback.from_user.id, plan, lang)
        await callback.answer()
    except Exception:
        log.exception("Could not create Stars invoice")
        await callback.answer(tr(lang, "checkout_error"), show_alert=True)


@dp.pre_checkout_query()
async def process_pre_checkout(query: PreCheckoutQuery):
    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            """SELECT telegram_id, plan, amount, currency, status
               FROM payment_orders WHERE payload=?""",
            (query.invoice_payload,),
        )
        order = await cursor.fetchone()

    valid = bool(
        order
        and order[0] == query.from_user.id
        and order[2] == query.total_amount
        and order[3] == query.currency == CURRENCY
        and order[4] == "pending"
        and order[1] == "pro"
    )
    if valid:
        await query.answer(ok=True)
    else:
        await query.answer(ok=False, error_message="Order validation failed. Please create a new invoice.")


@dp.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    charge_id = payment.telegram_payment_charge_id
    payload = payment.invoice_payload
    now = datetime.now(timezone.utc)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            """SELECT telegram_id, plan, amount, currency, status
               FROM payment_orders WHERE payload=?""",
            (payload,),
        )
        order = await cursor.fetchone()
        existing = await db.execute(
            "SELECT 1 FROM payments WHERE telegram_charge_id=? OR payload=?",
            (charge_id, payload),
        )
        duplicate = await existing.fetchone()
        if duplicate:
            await db.commit()
            return
        if not order or order[0] != message.from_user.id or order[2] != payment.total_amount or order[3] != payment.currency or payment.currency != CURRENCY or order[4] != "pending":
            await db.rollback()
            log.error("Unmatched successful payment from user %s", message.from_user.id)
            await message.answer("Оплата получена, но заказ требует проверки поддержки. Используй /paysupport.")
            return

        user_cursor = await db.execute(
            "SELECT plan, plan_expires_at FROM users WHERE telegram_id=?",
            (message.from_user.id,),
        )
        user_row = await user_cursor.fetchone()
        current_plan = user_row[0] if user_row else "free"
        expiry_raw = user_row[1] if user_row else None
        base = now
        if current_plan == order[1] and expiry_raw:
            try:
                current_expiry = datetime.fromisoformat(expiry_raw)
                if current_expiry > now:
                    base = current_expiry
            except ValueError:
                pass
        expires = base + timedelta(days=PLAN_DAYS)
        expires_iso = expires.isoformat()
        await db.execute(
            "INSERT INTO payments(telegram_charge_id, payload, telegram_id, amount, currency) VALUES (?, ?, ?, ?, ?)",
            (charge_id, payload, message.from_user.id, payment.total_amount, payment.currency),
        )
        await db.execute(
            "UPDATE payment_orders SET status='paid' WHERE payload=?",
            (payload,),
        )
        await db.execute(
            "UPDATE users SET plan=?, plan_expires_at=? WHERE telegram_id=?",
            (order[1], expires_iso, message.from_user.id),
        )
        await db.commit()

    lang = await get_language(message.from_user.id)
    await message.answer(
        tr(lang, "paid", plan=PLAN_LABELS[order[1]], expires=expires.strftime("%Y-%m-%d %H:%M UTC")),
        reply_markup=main_keyboard(lang),
    )


@dp.callback_query(F.data.startswith("menu:"))
async def menu_action(callback: CallbackQuery):
    lang = await get_language(callback.from_user.id)
    t = TEXTS[lang]
    action = callback.data.split(":", 1)[1]

    if action == "home":
        await callback.message.answer(
            welcome_text(lang),
            reply_markup=main_keyboard(lang),
            parse_mode="HTML",
        )
    elif action == "chat":
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE users SET ai_mode='chat' WHERE telegram_id=?", (callback.from_user.id,))
            await db.commit()
        await callback.message.answer(tr(lang, "chat_mode"))
    elif action == "writer":
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE users SET ai_mode='writer' WHERE telegram_id=?", (callback.from_user.id,))
            await db.commit()
        await callback.message.answer(tr(lang, "writer_mode"))
    elif action == "images":
        await callback.message.answer(tr(lang, "images_unavailable"))
    elif action == "slides":
        await callback.message.answer("📊 Для создания презентации отправь: /slides тема презентации. Функция доступна PRO.")
    elif action == "profile":
        await callback.message.answer(
            await build_profile_text(callback.from_user.id, lang),
            parse_mode="HTML",
        )
    elif action == "plans":
        await callback.message.answer(tr(lang, "plans"), reply_markup=plans_keyboard(lang), parse_mode="HTML")
    elif action == "language":
        await callback.message.answer(t["choose_language"], reply_markup=language_keyboard())
    await callback.answer()


@dp.message(F.text.in_({label for values in TEXTS.values() for label in (values["chat"], values["images"], values["writer"], values["profile"], values["language"], values["rules"], values["support"])} | {"Slides", "Premium"}))
async def reply_menu_action(message: Message):
    """Handle persistent Reply-keyboard buttons."""
    if not message.text:
        return
    lang = await get_language(message.from_user.id)
    t = TEXTS[lang]
    text = message.text.strip()

    if text == t["chat"]:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE users SET ai_mode='chat' WHERE telegram_id=?", (message.from_user.id,))
            await db.commit()
        await message.answer(tr(lang, "chat_mode"), reply_markup=main_keyboard(lang))
    elif text == t["writer"]:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE users SET ai_mode='writer' WHERE telegram_id=?", (message.from_user.id,))
            await db.commit()
        await message.answer(tr(lang, "writer_mode"), reply_markup=main_keyboard(lang))
    elif text == t["images"]:
        await message.answer("🖼 Чтобы создать изображение, отправь команду:\n/image описание картинки", reply_markup=main_keyboard(lang))
    elif text == "Slides":
        await message.answer("📊 Для презентации отправь: /slides тема презентации. Функция доступна PRO.", reply_markup=main_keyboard(lang))
    elif text == t["profile"]:
        row = await get_user(message.from_user.id)
        if row is None:
            await save_user(message.from_user, lang)
            row = await get_user(message.from_user.id)
        await message.answer(
            await build_profile_text(message.from_user.id, lang),
            reply_markup=main_keyboard(lang),
            parse_mode="HTML",
        )
    elif text == "Premium":
        await message.answer(tr(lang, "plans"), reply_markup=plans_keyboard(lang), parse_mode="HTML")
    elif text == t["language"]:
        await message.answer(t["choose_language"], reply_markup=language_keyboard())
    elif text == t["rules"]:
        await message.answer(RULES_TEXT.get(lang, RULES_TEXT["ru"]), parse_mode="HTML", reply_markup=main_keyboard(lang))
    elif text == t["support"]:
        await support_command(message)


_MATH_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def calculate_expression(text: str):
    """Safely evaluate a plain arithmetic expression without calling the AI."""
    expression = text.strip()
    if len(expression) > 200 or not re.fullmatch(r"[0-9\s()+*/%.-]+", expression):
        return None
    if not re.search(r"[+*/%]", expression) and not re.search(r"(?<!^)-", expression):
        return None
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        return None

    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in _MATH_OPERATORS:
            return _MATH_OPERATORS[type(node.op)](visit(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _MATH_OPERATORS:
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 10**100):
                raise ValueError("Expression is too large")
            return _MATH_OPERATORS[type(node.op)](left, right)
        raise ValueError("Unsupported expression")

    try:
        result = visit(tree)
        if isinstance(result, float) and not math.isfinite(result):
            return None
        if isinstance(result, int) and len(str(abs(result))) > 2000:
            return None
        return str(result)
    except (ArithmeticError, OverflowError, ValueError, TypeError):
        return None



def build_presentation_bytes(deck: dict) -> bytes:
    """Build a clean, text-first 16:9 PowerPoint deck with consistent NEXORA styling."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
    from pptx.util import Inches, Pt

    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)

    navy = RGBColor(13, 19, 38)
    panel = RGBColor(24, 34, 60)
    accent = RGBColor(112, 99, 255)
    cyan = RGBColor(67, 205, 220)
    white = RGBColor(245, 247, 255)
    muted = RGBColor(173, 184, 207)

    title = str(deck.get("title") or "NEXORA AI Presentation").strip()[:120]
    subtitle = str(deck.get("subtitle") or "Created with NEXORA AI").strip()[:220]
    slides = deck.get("slides")
    if not isinstance(slides, list):
        raise ValueError("AI presentation data has no slides")

    clean_slides = []
    for item in slides[:8]:
        if not isinstance(item, dict):
            continue
        slide_title = str(item.get("title") or "").strip()[:100]
        raw_bullets = item.get("bullets")
        if not slide_title or not isinstance(raw_bullets, list):
            continue
        bullets = [str(value).strip()[:260] for value in raw_bullets if str(value).strip()]
        if bullets:
            clean_slides.append((slide_title, bullets[:5]))
    if len(clean_slides) < 3:
        raise ValueError("AI produced fewer than three usable content slides")

    def add_text(slide, x, y, w, h, value, size, color, bold=False, font="Aptos"):
        shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        frame = shape.text_frame
        frame.clear()
        frame.word_wrap = True
        frame.margin_left = Inches(0.02)
        frame.margin_right = Inches(0.02)
        frame.margin_top = Inches(0.02)
        frame.margin_bottom = Inches(0.02)
        paragraph = frame.paragraphs[0]
        paragraph.text = value
        paragraph.font.name = font
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = color
        return shape

    def add_rect(slide, x, y, w, h, color, radius=False):
        kind = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
        shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
        shape.fill.solid()
        shape.fill.fore_color.rgb = color
        shape.line.fill.background()
        return shape

    # Cover
    cover = presentation.slides.add_slide(presentation.slide_layouts[6])
    cover.background.fill.solid()
    cover.background.fill.fore_color.rgb = navy
    add_rect(cover, 0, 0, 0.16, 7.5, accent)
    add_rect(cover, 0.85, 1.18, 1.25, 0.08, cyan)
    add_text(cover, 0.88, 1.55, 10.9, 0.45, "N E X O R A   A I   /   PRESENTATION", 13, cyan, True)
    add_text(cover, 0.85, 2.35, 11.4, 2.0, title, 34, white, True)
    add_text(cover, 0.9, 4.65, 10.7, 0.95, subtitle, 19, muted)
    add_rect(cover, 0.9, 6.55, 11.5, 0.015, panel)
    add_text(cover, 0.9, 6.72, 5.0, 0.28, "NEXORA AI  •  KNOWLEDGE, CLEARLY", 9, muted, True)

    # Content slides
    for slide_number, (slide_title, bullets) in enumerate(clean_slides, start=1):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = navy
        add_rect(slide, 0, 0, 13.333, 0.12, accent)
        add_text(slide, 0.72, 0.48, 10.9, 0.38, "NEXORA AI  /  KEY IDEAS", 10, cyan, True)
        add_text(slide, 0.72, 0.95, 11.7, 0.85, slide_title, 27, white, True)

        top = 2.0
        available = 4.55
        gap = 0.16
        card_h = min(1.12, (available - gap * max(0, len(bullets) - 1)) / max(1, len(bullets)))
        for bullet_index, bullet in enumerate(bullets):
            y = top + bullet_index * (card_h + gap)
            add_rect(slide, 0.78, y, 11.75, card_h, panel, radius=True)
            marker = slide.shapes.add_shape(
                MSO_SHAPE.OVAL, Inches(1.02), Inches(y + card_h / 2 - 0.17),
                Inches(0.34), Inches(0.34)
            )
            marker.fill.solid()
            marker.fill.fore_color.rgb = accent if bullet_index % 2 == 0 else cyan
            marker.line.fill.background()
            number = marker.text_frame
            number.clear()
            number.vertical_anchor = MSO_ANCHOR.MIDDLE
            number.paragraphs[0].alignment = PP_ALIGN.CENTER
            number.paragraphs[0].text = str(bullet_index + 1)
            number.paragraphs[0].font.name = "Aptos"
            number.paragraphs[0].font.size = Pt(10)
            number.paragraphs[0].font.bold = True
            number.paragraphs[0].font.color.rgb = white
            add_text(slide, 1.58, y + 0.12, 10.45, card_h - 0.2, bullet, 17, white)

        add_rect(slide, 0.78, 6.88, 11.75, 0.012, panel)
        add_text(slide, 0.8, 6.98, 8.0, 0.22, "NEXORA AI  •  GENERATED PRESENTATION", 8, muted)
        add_text(slide, 11.55, 6.95, 0.9, 0.25, f"{slide_number:02d}", 9, cyan, True)

    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()

def extract_json_object(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith(chr(96) * 3):
        cleaned = cleaned.replace(chr(96) * 3 + "json", "", 1).replace(chr(96) * 3, "").strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("AI did not return valid presentation JSON")
    data = json.loads(cleaned[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("Presentation data must be an object")
    return data


@dp.message(Command("image"))
async def image_generation_command(message: Message):
    lang = await get_language(message.from_user.id)
    prompt = (message.text or "").partition(" ")[2].strip()
    if not prompt:
        await message.answer("Напиши описание после команды, например: /image уютная библиотека в стиле акварели")
        return
    if not is_ai_configured("primary"):
        await message.answer(tr(lang, "ai_off"))
        return
    allowed, tier = await consume_pro_feature(message.from_user.id, "images")
    if not allowed:
        daily_limit = PRO_DAILY_IMAGES if tier == "limit" else FREE_DAILY_IMAGES
        await message.answer(
            f"На сегодня лимит изображений исчерпан ({daily_limit} в день). "
            "Лимит обновится завтра."
        )
        return
    waiting = await message.answer("✨ <b>NEXORA AI</b>\n🎨 Создаю изображение по твоему описанию…", parse_mode="HTML")
    try:
        image_bytes = await generate_image(prompt)
        await message.answer_photo(BufferedInputFile(image_bytes, filename="nexora-image.jpg"))
        await waiting.delete()
    except Exception:
        log.exception("PRO image generation failed")
        await waiting.edit_text("Не получилось создать изображение. Попробуй изменить описание или повторить позже.")


@dp.message(Command("slides"))
async def slides_generation_command(message: Message):
    lang = await get_language(message.from_user.id)
    topic = (message.text or "").partition(" ")[2].strip()
    if not topic:
        await message.answer("Напиши тему после команды, например: /slides Солнечная система")
        return
    if not is_ai_configured("primary"):
        await message.answer(tr(lang, "ai_off"))
        return

    allowed, reason = await consume_pro_feature(message.from_user.id, "slides")
    if not allowed:
        if reason == "limit":
            await message.answer(f"Лимит PRO: {PRO_DAILY_SLIDES} презентации в день.")
        else:
            await message.answer(
                "Создание презентаций доступно только с активной подпиской PRO.",
                reply_markup=plans_keyboard(lang),
            )
        return

    waiting = await message.answer("Готовлю презентацию PowerPoint…")
    try:
        instruction = (
            "Create a polished, accurate, school-friendly PowerPoint outline in the same language as the topic. "
            "Return ONLY compact valid JSON with exactly these keys: title, subtitle, slides. "
            "Create exactly 5 slides. Every slide must have a short title and exactly 3 concise, factual bullet strings. "
            "Use plain text only. No markdown, no code fences, no commentary. "
            "Avoid repeating the same idea. Make the slides flow logically: introduction, key concepts, examples, "
            "important details, conclusion. Close every quote and brace. "
            "Topic: " + topic[:500]
        )
        outline = await generate_reply(
            message.from_user.id, instruction, mode="writer", max_tokens=2600, account="primary"
        )
        try:
            deck = extract_json_object(outline)
            file_bytes = build_presentation_bytes(deck)
        except (ValueError, json.JSONDecodeError, TypeError):
            repair_instruction = (
                "Convert the following draft into one valid compact JSON object with exactly the keys "
                "title, subtitle, slides. Include 5 slides, each with a title and exactly 3 concise bullet strings. "
                "Keep the original topic and facts. Return JSON only, with all quotes and braces closed.\n\n"
                "Draft:\n" + outline[:7000]
            )
            repaired = await generate_reply(
                message.from_user.id, repair_instruction, mode="writer", max_tokens=2600, account="primary"
            )
            deck = extract_json_object(repaired)
            file_bytes = build_presentation_bytes(deck)

        safe_name = re.sub(
            r"[^a-zA-Z0-9_-]+", "_",
            str(deck.get("title") or "nexora_presentation")
        )[:45].strip("_")
        filename = (safe_name or "nexora_presentation") + ".pptx"
        await message.answer_document(
            BufferedInputFile(file_bytes, filename=filename),
            caption="Презентация готова.",
        )
        await waiting.delete()
    except Exception:
        log.exception("PRO presentation generation failed")
        await refund_pro_feature(message.from_user.id, "slides")
        await waiting.edit_text(
            "Не получилось собрать презентацию. Дневной лимит восстановлен. "
            "Попробуй уточнить тему и повторить запрос."
        )


@dp.message(F.photo)
async def photo_handler(message: Message, bot: Bot):
    lang = await get_language(message.from_user.id)
    if not is_ai_configured("secondary"):
        await message.answer(tr(lang, "ai_off"))
        return

    allowed, plan, used, limit = await consume_request(message.from_user.id)
    if not allowed:
        await message.answer(tr(lang, "limit"), reply_markup=plans_keyboard(lang))
        return

    photo = message.photo[-1]
    if photo.file_size and photo.file_size > 8 * 1024 * 1024:
        await message.answer("Фото слишком большое. Отправь изображение размером до 8 МБ.")
        return

    waiting = await message.answer("🖼 Изучаю фотографию...")
    try:
        telegram_file = await bot.get_file(photo.file_id)
        buffer = await bot.download_file(telegram_file.file_path)
        image_bytes = buffer.getvalue() if hasattr(buffer, "getvalue") else buffer.read()
        prompt = message.caption or (
            "Распознай задание на фотографии. Реши его и подробно, "
            "но понятно объясни ход решения. Если это не задание, опиши "
            "изображение и помоги с вопросом по нему."
        )
        answer = await analyze_image(image_bytes, "image/jpeg", prompt)
        await deliver_long_answer(message, waiting, answer)
    except Exception:
        log.exception("Image analysis failed")
        await waiting.edit_text("Не получилось разобрать фото. Попробуй отправить более чёткое изображение.")


@dp.message(F.voice | F.audio)
async def audio_handler(message: Message, bot: Bot):
    lang = await get_language(message.from_user.id)
    if not is_ai_configured("secondary"):
        await message.answer(tr(lang, "ai_off"))
        return

    allowed, plan, used, limit = await consume_request(message.from_user.id)
    if not allowed:
        await message.answer(tr(lang, "limit"), reply_markup=plans_keyboard(lang))
        return

    audio = message.voice or message.audio
    if audio.file_size and audio.file_size > 18 * 1024 * 1024:
        await message.answer("Аудиофайл слишком большой. Отправь запись до 18 МБ.")
        return

    waiting = await message.answer("🎧 Расшифровываю аудио...")
    try:
        telegram_file = await bot.get_file(audio.file_id)
        buffer = await bot.download_file(telegram_file.file_path)
        audio_bytes = buffer.getvalue() if hasattr(buffer, "getvalue") else buffer.read()
        transcript = await transcribe_audio(audio_bytes)
        try:
            answer = await generate_reply(
                message.from_user.id,
                "Пользователь прислал аудиозапись. Вот её расшифровка:\n"
                + transcript
                + "\n\nЕсли это вопрос или задание — ответь на него. "
                  "Если это лекция или объяснение — сделай краткий пересказ "
                  "и выдели главные мысли. Отвечай на языке записи.",
                mode="chat",
            )
            result = "📝 Расшифровка:\n" + transcript + "\n\n💡 Ответ:\n" + answer
        except Exception:
            log.exception("Audio follow-up answer failed; returning transcript")
            result = "📝 Расшифровка:\n" + transcript
        await deliver_long_answer(message, waiting, result)
    except Exception:
        log.exception("Audio transcription failed")
        await waiting.edit_text("Не получилось распознать аудио. Попробуй отправить запись ещё раз.")


@dp.message()
async def chat_fallback(message: Message, bot: Bot):
    if not message.text or message.text.startswith("/"):
        return
    lang = await get_language(message.from_user.id)
    calculation = calculate_expression(message.text)
    if calculation is not None:
        await message.answer(f"= {calculation}")
        return
    if not is_ai_configured("secondary"):
        await message.answer(tr(lang, "ai_off"))
        return

    allowed, plan, used, limit = await consume_request(message.from_user.id)
    if not allowed:
        await message.answer(tr(lang, "limit"), reply_markup=plans_keyboard(lang))
        return

    row = await get_user(message.from_user.id)
    mode = row["ai_mode"] if row else "chat"
    waiting = await message.answer("⏳")
    try:
        answer = await generate_reply(message.from_user.id, message.text, mode=mode)
        await deliver_long_answer(message, waiting, answer)
        await send_mood_sticker(message, bot, message.text)
    except AIConfigurationError:
        await waiting.edit_text(tr(lang, "ai_off"))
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
