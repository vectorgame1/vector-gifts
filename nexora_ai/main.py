import ast
import html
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
    PLUS_PRICE_STARS, PRO_PRICE_STARS, SUPPORT_USERNAME,
)
from i18n import LANGUAGES, TEXTS, detect_language
from verification import VerificationMiddleware, verification_enabled, is_user_verified, verification_keyboard, verification_prompt
from ai_client import (
    AIConfigurationError, generate_reply, is_ai_configured, clear_history,
    analyze_image, transcribe_audio, generate_image, is_chat_configured,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexora")
dp = Dispatcher()
if verification_enabled():
    dp.message.middleware(VerificationMiddleware())
    dp.callback_query.middleware(VerificationMiddleware())

PLAN_LIMITS = {"free": 20, "plus": 100, "pro": 300}
PLAN_LABELS = {"free": "FREE", "plus": "PLUS", "pro": "PRO"}
PLAN_PRICES = {"plus": PLUS_PRICE_STARS, "pro": PRO_PRICE_STARS}
PLAN_RANK = {"free": 0, "plus": 1, "pro": 2}
FREE_DAILY_IMAGES = 2
PLUS_DAILY_IMAGES = 3
PRO_DAILY_IMAGES = 5
PRO_DAILY_SLIDES = 3
PLAN_DAYS = 30
CURRENCY = "XTR"
STAR_PACKS = {"credits_10": {"credits": 10, "price": 10}, "credits_30": {"credits": 30, "price": 25}, "credits_70": {"credits": 70, "price": 50}, "credits_150": {"credits": 150, "price": 90}}

BILLING_TEXT = {
    "ru": {
        "plans": "💎 <b>NEXORA PREMIUM</b>\n\nFREE — 20 AI-запросов в день.\nPLUS — 75 ⭐ / 30 дней · 100 AI-запросов в день.\nPRO — 150 ⭐ / 30 дней · 300 AI-запросов в день + презентации PowerPoint.\n\nТарифы не продлеваются автоматически.",
        "profile": "👤 <b>Твой профиль</b>\nID: <code>{user_id}</code>\nТариф: <b>{plan}</b>\nИспользовано сегодня: {used}/{limit}\nДействует до: {expires}",
        "buy": "Оплатить {plan} за {price} ⭐",
        "unavailable": "Покупка этого тарифа пока не настроена.",
        "paid": "✅ Оплата получена! Тариф {plan} активирован до {expires}.",
        "limit": "На сегодня лимит AI-запросов исчерпан. Выбери тариф с большим лимитом.",
        "support": "По вопросам платежей напиши: {support}",
        "terms": "NEXORA AI предоставляет цифровые AI-функции. PLUS и PRO оплачиваются внутри Telegram в Stars (XTR), действуют 30 дней и не продлеваются автоматически. Пакеты дополнительных AI-запросов — разовая покупка без срока подписки. Для вопросов по оплате используй /paysupport. Запросы к AI могут обрабатываться сторонним AI-провайдером.",
        "chat_mode": "💬 Режим AI Chat включён. Напиши сообщение.",
        "writer_mode": "✍️ Режим AI Writer включён. Напиши, какой текст нужно создать или отредактировать.",
        "images_unavailable": "🖼 Бесплатно доступно 2 изображения в день! Отправь: /image описание картинки.",
        "new_chat": "Контекст текущего диалога очищен.",
        "ai_off": "AI-провайдер не настроен. Администратору нужно добавить TRYFLAMA_API_KEY или резервные учётные данные Cloudflare.",
        "checkout_error": "Не удалось подтвердить заказ. Попробуй создать новый счёт.",
    },
    "be": {
        "plans": "💎 <b>NEXORA PREMIUM</b>\n\nFREE — 20 запытаў у дзень.\nPLUS — 75 ⭐ / 30 дзён · 100 запытаў у дзень.\nPRO — 150 ⭐ / 30 дзён · 300 запытаў у дзень + прэзентацыі PowerPoint.\n\nТарыфы не падаўжаюцца аўтаматычна.",
        "profile": "👤 <b>Твой профіль</b>\nID: <code>{user_id}</code>\nТарыф: <b>{plan}</b>\nСёння выкарыстана: {used}/{limit}\nДзейнічае да: {expires}",
        "buy": "Аплаціць {plan} за {price} ⭐",
        "unavailable": "Купля гэтага тарыфу пакуль не наладжана.",
        "paid": "✅ Аплата атрымана! Тарыф {plan} актыўны да {expires}.",
        "limit": "Дзённы ліміт AI-запытаў вычарпаны. Абяры іншы тарыф.",
        "support": "Пытанні па аплаце: {support}",
        "terms": "NEXORA AI прадастаўляе лічбавыя AI-функцыі. PLUS і PRO аплачваюцца ў Telegram Stars (XTR), дзейнічаюць 30 дзён і не падаўжаюцца аўтаматычна. Падтрымка: /paysupport.",
        "chat_mode": "💬 Рэжым AI Chat уключаны. Напішы паведамленне.",
        "writer_mode": "✍️ Рэжым AI Writer уключаны. Напішы, які тэкст стварыць або адрэдагаваць.",
        "images_unavailable": "🖼 Генерацыя выяў пакуль не падключана.",
        "new_chat": "Кантэкст дыялогу ачышчаны.",
        "ai_off": "AI-правайдар не наладжаны. Адміністратару трэба дадаць TRYFLAMA_API_KEY або рэзервовыя ўліковыя даныя Cloudflare.",
        "checkout_error": "Не атрымалася пацвердзіць заказ. Ствары новы рахунак.",
    },
    "en": {
        "plans": "💎 <b>NEXORA PREMIUM</b>\n\nFREE — 20 AI requests per day.\nPLUS — 75 ⭐ / 30 days · 100 AI requests per day.\nPRO — 150 ⭐ / 30 days · 300 AI requests per day + PowerPoint presentations.\n\nPlans do not auto-renew.",
        "profile": "👤 <b>Your profile</b>\nID: <code>{user_id}</code>\nPlan: <b>{plan}</b>\nUsed today: {used}/{limit}\nExpires: {expires}",
        "buy": "Buy {plan} for {price} ⭐",
        "unavailable": "This plan is not available yet.",
        "paid": "✅ Payment received! {plan} is active until {expires}.",
        "limit": "Your daily AI request limit is reached. Choose a plan with a higher limit.",
        "support": "For payment support, contact: {support}",
        "terms": "NEXORA AI provides digital AI features. PLUS and PRO are paid inside Telegram in Stars (XTR), last 30 days, and do not auto-renew. Extra AI request packs are one-time purchases with no subscription. For payment issues use /paysupport. AI requests may be processed by a third-party AI provider.",
        "chat_mode": "💬 AI Chat mode is on. Send a message.",
        "writer_mode": "✍️ AI Writer mode is on. Tell me what to write or edit.",
        "images_unavailable": "🖼 2 free images per day! Send: /image describe your image.",
        "new_chat": "The current conversation context has been cleared.",
        "ai_off": "The AI provider is not configured. The operator must add TRYFLAMA_API_KEY or Cloudflare fallback credentials.",
        "checkout_error": "The order could not be verified. Please create a new invoice.",
    },
    "pl": {
        "plans": "💎 <b>NEXORA PREMIUM</b>\n\nFREE — 20 zapytań AI dziennie.\nPLUS — 75 ⭐ / 30 dni · 100 zapytań AI dziennie.\nPRO — 150 ⭐ / 30 dni · 300 zapytań AI dziennie + prezentacje PowerPoint.\n\nPlany nie odnawiają się automatycznie.",
        "profile": "👤 <b>Twój profil</b>\nID: <code>{user_id}</code>\nPlan: <b>{plan}</b>\nDziś użyto: {used}/{limit}\nWygasa: {expires}",
        "buy": "Kup {plan} za {price} ⭐",
        "unavailable": "Ten plan nie jest jeszcze skonfigurowany.",
        "paid": "✅ Płatność otrzymana! Plan {plan} jest aktywny do {expires}.",
        "limit": "Dzienny limit zapytań AI został osiągnięty. Wybierz wyższy plan.",
        "support": "Pomoc dotycząca płatności: {support}",
        "terms": "NEXORA AI udostępnia cyfrowe funkcje AI. PLUS i PRO są opłacane w Telegram Stars (XTR), działają przez 30 dni i nie odnawiają się automatycznie. Pomoc: /paysupport.",
        "chat_mode": "💬 Włączono tryb AI Chat. Napisz wiadomość.",
        "writer_mode": "✍️ Włączono AI Writer. Napisz, jaki tekst utworzyć lub poprawić.",
        "images_unavailable": "🖼 2 darmowe obrazy dziennie! Wyślij: /image opisz obraz.",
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
        [KeyboardButton(text=t["chat"]), KeyboardButton(text=t["writer"])],
        [KeyboardButton(text=t["tools"]), KeyboardButton(text=t["store"])],
        [KeyboardButton(text=t["calculator"]), KeyboardButton(text=t["translator"])],
        [KeyboardButton(text=t["images"]), KeyboardButton(text=t["slides"])],
        [KeyboardButton(text=t["profile"]), KeyboardButton(text=t["premium"])],
        [KeyboardButton(text=t["language"]), KeyboardButton(text=t["settings"])],
        [KeyboardButton(text=t["rules"]), KeyboardButton(text=t["support"])],
    ]
    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder={
            "ru": "✦ Выбери инструмент NEXORA…",
            "be": "✦ Абяры інструмент NEXORA…",
            "en": "✦ Choose a NEXORA tool…",
            "pl": "✦ Wybierz narzędzie NEXORA…",
        }.get(lang, "✦ Choose a NEXORA tool…"),
    )



PENDING_TOOLS = {}


def clear_pending_tool(user_id: int) -> None:
    """Discard a queued one-shot tool when the user changes context."""
    PENDING_TOOLS.pop(user_id, None)


TOOL_PROMPTS = {
    "summary": "Summarize this text. Extract the key points and conclusions.\n\n",
    "explain": "Explain this topic in simple language, step by step, with an example.\n\n",
    "ideas": "Generate 10 original, practical ideas about this topic with short explanations.\n\n",
    "improve": "Improve this text for clarity and correctness while preserving its meaning. Return the revised version and briefly list key changes.\n\n",
    "quiz": "Create an 8-question quiz with four options per question, identify the correct answer and explain it briefly. Match the user's language.\n\n",
    "flashcards": "Create 10 concise study flashcards in QUESTION — ANSWER format. Focus on key concepts and match the user's language.\n\n",
    "study_plan": "Create a realistic, encouraging study plan with short sessions, practice and review. Match the user's language.\n\n",
}

def tools_keyboard(lang="ru"):
    labels = {
        "ru": [("📝 Краткое содержание", "summary"), ("🧠 Объяснить тему", "explain"), ("💡 Генератор идей", "ideas"), ("✨ Улучшить текст", "improve"), ("🧪 Создать тест", "quiz"), ("🗂 Карточки для учёбы", "flashcards"), ("📅 План обучения", "study_plan")],
        "en": [("📝 Summarize", "summary"), ("🧠 Explain a topic", "explain"), ("💡 Idea generator", "ideas"), ("✨ Improve text", "improve"), ("🧪 Make a quiz", "quiz"), ("🗂 Study flashcards", "flashcards"), ("📅 Study plan", "study_plan")],
    }
    builder = InlineKeyboardBuilder()
    for label, key in labels.get(lang, labels["ru"]):
        builder.button(text=label, callback_data=f"tool:{key}")
    builder.button(text=("⬅️ Главное меню" if lang == "ru" else "⬅️ Main menu"), callback_data="menu:home")
    builder.adjust(2, 2, 2, 1)
    return builder.as_markup()


def settings_keyboard(mode: str, lang: str = "ru", style: str = "balanced") -> InlineKeyboardMarkup:
    labels = {
        "ru": {"chat": "💬 AI Чат", "writer": "✍️ AI Писатель", "language": "🌐 Язык", "clear": "🧹 Очистить историю", "profile": "👤 Мой профиль", "home": "⌂ Главное меню", "style": {"concise": "Кратко", "balanced": "Сбалансированно", "detailed": "Подробно"}},
        "en": {"chat": "💬 AI Chat", "writer": "✍️ AI Writer", "language": "🌐 Language", "clear": "🧹 Clear history", "profile": "👤 My profile", "home": "⌂ Main menu", "style": {"concise": "Concise", "balanced": "Balanced", "detailed": "Detailed"}},
    }
    t = labels.get(lang, labels["ru"])
    kb = InlineKeyboardBuilder()
    kb.button(text=("✅ " if mode == "chat" else "") + t["chat"], callback_data="settings:mode:chat")
    kb.button(text=("✅ " if mode == "writer" else "") + t["writer"], callback_data="settings:mode:writer")
    for key in ("concise", "balanced", "detailed"):
        kb.button(text=("🔹 " if style == key else "") + t["style"][key], callback_data=f"settings:style:{key}")
    kb.button(text=t["language"], callback_data="menu:language")
    kb.button(text=t["clear"], callback_data="settings:clear")
    kb.button(text=t["profile"], callback_data="settings:profile")
    kb.button(text=t["home"], callback_data="settings:home")
    kb.adjust(2, 3, 2, 2)
    return kb.as_markup()


def settings_summary(mode: str, lang: str, style: str) -> str:
    titles = {
        "ru": ("⚙️ <b>Настройки NEXORA</b>", "Текущий режим:", "Стиль ответов:"),
        "en": ("⚙️ <b>NEXORA settings</b>", "Current mode:", "Response style:"),
    }
    style_names = {
        "ru": {"concise": "Кратко", "balanced": "Сбалансированно", "detailed": "Подробно"},
        "en": {"concise": "Concise", "balanced": "Balanced", "detailed": "Detailed"},
    }
    title, mode_title, style_title = titles.get(lang, titles["ru"])
    mode_label = "AI Writer" if mode == "writer" else "AI Chat"
    style_label = style_names.get(lang, style_names["ru"]).get(style, "Сбалансированно")
    return f"{title}\n{mode_title} <b>{mode_label}</b>\n{style_title} <b>{style_label}</b>"


def language_keyboard(lang: str = "ru") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for code, label in LANGUAGES.items():
        kb.button(text=label, callback_data=f"lang:{code}")
    kb.button(text=("⬅️ Главное меню" if lang == "ru" else "⬅️ Main menu"), callback_data="menu:home")
    kb.adjust(2, 2, 1)
    return kb.as_markup()


def plans_keyboard(lang: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for plan in ("plus", "pro"):
        price = PLAN_PRICES[plan]
        label = PLAN_LABELS[plan]
        if price > 0:
            kb.button(text=tr(lang, "buy", plan=label, price=price), callback_data=f"buy:{plan}")
        else:
            kb.button(text=f"{label} · скоро", callback_data=f"buy:{plan}")
    back_labels = {"ru": "⬅️ Главное меню", "be": "⬅️ Галоўнае меню", "en": "⬅️ Main menu", "pl": "⬅️ Menu główne"}
    kb.button(text=back_labels.get(lang, back_labels["ru"]), callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


async def init_db() -> None:
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA busy_timeout=15000")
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
            "bonus_requests": "ALTER TABLE users ADD COLUMN bonus_requests INTEGER NOT NULL DEFAULT 0",
            "bonus_requests_used_today": "ALTER TABLE users ADD COLUMN bonus_requests_used_today INTEGER NOT NULL DEFAULT 0",
            "response_style": "ALTER TABLE users ADD COLUMN response_style TEXT NOT NULL DEFAULT 'balanced'",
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
        await db.execute("DROP TABLE IF EXISTS mood_stickers")
        await db.execute("DROP TABLE IF EXISTS mood_pending")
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
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        cursor = await db.execute(
            "SELECT language FROM users WHERE telegram_id = ?", (user.id,)
        )
        row = await cursor.fetchone()
        selected = language if language in LANGUAGES else (row[0] if row and row[0] in LANGUAGES else detect_language(user.language_code))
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
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM users WHERE telegram_id = ?", (user_id,))
        return await cursor.fetchone()


async def get_language(user_id: int) -> str:
    row = await get_user(user_id)
    return row["language"] if row and row["language"] in LANGUAGES else "ru"


def parse_plan_expiry(value: str | None) -> datetime | None:
    """Parse stored subscription expiry timestamps as timezone-aware UTC."""
    if not value:
        return None
    try:
        expiry = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return expiry.astimezone(timezone.utc)


async def get_active_plan(row) -> tuple[str, str]:
    plan = row["plan"] or "free"
    expires = row["plan_expires_at"]
    if plan != "free":
        expiry = parse_plan_expiry(expires)
        if expiry is None or expiry <= datetime.now(timezone.utc):
            async with aiosqlite.connect(DB_PATH, timeout=15) as db:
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
        return "Профиль пока не найден. Отправь /start." if lang == "ru" else "Profile not found yet. Send /start."
    lang = lang if lang in LANGUAGES else "ru"
    plan, expires = await get_active_plan(row)
    today = datetime.now(timezone.utc).date().isoformat()
    used = row["daily_requests"] if row["usage_date"] == today else 0
    images_used = row["daily_images"] if row["usage_date"] == today else 0
    slides_used = row["daily_slides"] if row["usage_date"] == today else 0
    unlimited = user_id in ADMIN_IDS
    cap = PLAN_LIMITS[plan]
    ratio = min(1.0, used / cap) if cap else 0
    filled = 10 if unlimited else min(10, int(ratio * 10))
    bar = "█" * filled + "░" * (10 - filled)
    quota = f"{used} / ∞" if unlimited else f"{used} / {cap}"
    display_name = html.escape((row["first_name"] or row["username"] or "NEXORA user")[:64])
    mode = row["ai_mode"] if row["ai_mode"] in {"chat", "writer"} else "chat"
    image_limit = PRO_DAILY_IMAGES if plan == "pro" else PLUS_DAILY_IMAGES if plan == "plus" else FREE_DAILY_IMAGES
    slides_limit = PRO_DAILY_SLIDES if plan == "pro" else 0
    bonus_requests = row["bonus_requests"] if "bonus_requests" in row.keys() else 0
    if lang == "ru":
        plan_display = "Безлимитный доступ" if unlimited else PLAN_LABELS[plan]
        note = "Лимит запросов не ограничен" if unlimited else f"Использовано {int(ratio * 100)}% дневного лимита"
        expiry_label = "Без срока" if plan == "free" else expires
        mode_label = "AI Writer" if mode == "writer" else "AI Chat"
        slides_quota = str(slides_limit) if slides_limit else "недоступно"
        return (
            f"✦ <b>N E X O R A   A I</b>\n<b>ТВОЙ ПРОФИЛЬ</b>\n<i>{display_name}</i>\n\n"
            f"┌ <b>ТАРИФ</b>  <b>{plan_display}</b>\n├ <b>РЕЖИМ</b>  {mode_label}\n└ <b>СТАТУС</b>  Аккаунт активен\n\n"
            f"📊 <b>AI-ЗАПРОСЫ СЕГОДНЯ</b>\n<code>{bar}</code>\n<b>{quota}</b>\n<i>{note}</i>\n\n"
            f"⭐ <b>ДОПОЛНИТЕЛЬНЫЕ ЗАПРОСЫ</b>  {bonus_requests}\n"
            f"🖼 <b>ИЗОБРАЖЕНИЯ</b>  {images_used}/{image_limit}\n📑 <b>СЛАЙДЫ</b>  {slides_used}/{slides_quota}\n"
            f"◷ <b>ПОДПИСКА ДО</b>\n<code>{expiry_label}</code>"
        )
    plan_display = "Unlimited access" if unlimited else PLAN_LABELS[plan]
    note = "No request limit" if unlimited else f"{int(ratio * 100)}% of daily quota used"
    expiry_label = "No expiry" if plan == "free" else expires
    mode_label = "AI Writer" if mode == "writer" else "AI Chat"
    slides_quota = str(slides_limit) if slides_limit else "not available"
    if lang == "pl":
        plan_display = "Dostęp bez limitu" if unlimited else PLAN_LABELS[plan]
        note = "Brak limitu zapytań" if unlimited else f"Wykorzystano {int(ratio * 100)}% dziennego limitu"
        expiry_label = "Bez terminu" if plan == "free" else expires
        slides_quota = str(slides_limit) if slides_limit else "niedostępne"
        return (
            f"✦ <b>N E X O R A   A I</b>\n<b>TWÓJ PROFIL</b>\n<i>{display_name}</i>\n\n"
            f"┌ <b>PLAN</b>  <b>{plan_display}</b>\n├ <b>TRYB</b>  {mode_label}\n└ <b>STATUS</b>  Konto aktywne\n\n"
            f"📊 <b>ZAPYTANIA AI DZISIAJ</b>\n<code>{bar}</code>\n<b>{quota}</b>\n<i>{note}</i>\n\n"
            f"⭐ <b>DODATKOWE ZAPYTANIA</b>  {bonus_requests}\n"
            f"🖼 <b>OBRAZY</b>  {images_used}/{image_limit}\n📑 <b>SLAJDY</b>  {slides_used}/{slides_quota}\n"
            f"◷ <b>PLAN DO</b>\n<code>{expiry_label}</code>"
        )
    return (
        f"✦ <b>N E X O R A   A I</b>\n<b>YOUR PROFILE</b>\n<i>{display_name}</i>\n\n"
        f"┌ <b>PLAN</b>  <b>{plan_display}</b>\n├ <b>MODE</b>  {mode_label}\n└ <b>STATUS</b>  Account active\n\n"
        f"📊 <b>AI REQUESTS TODAY</b>\n<code>{bar}</code>\n<b>{quota}</b>\n<i>{note}</i>\n\n"
        f"⭐ <b>BONUS REQUESTS</b>  {bonus_requests}\n"
        f"🖼 <b>IMAGES</b>  {images_used}/{image_limit}\n📑 <b>SLIDES</b>  {slides_used}/{slides_quota}\n"
        f"◷ <b>PLAN EXPIRES</b>\n<code>{expiry_label}</code>"
    )


async def refund_request(user_id: int) -> None:
    """Restore one daily AI request after a failed provider operation."""
    if user_id in ADMIN_IDS:
        return
    today = datetime.now(timezone.utc).date().isoformat()
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        cursor = await db.execute(
            "SELECT bonus_requests_used_today FROM users WHERE telegram_id=? AND usage_date=?",
            (user_id, today),
        )
        row = await cursor.fetchone()
        if row and row[0] > 0:
            await db.execute(
                "UPDATE users SET bonus_requests=bonus_requests+1, "
                "bonus_requests_used_today=bonus_requests_used_today-1 WHERE telegram_id=?",
                (user_id,),
            )
        else:
            await db.execute(
                "UPDATE users SET daily_requests=MAX(0, daily_requests-1) "
                "WHERE telegram_id=? AND usage_date=?",
                (user_id, today),
            )
        await db.commit()


async def consume_request(user_id: int):
    today = datetime.now(timezone.utc).date().isoformat()
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            "SELECT plan, plan_expires_at, daily_requests, usage_date, bonus_requests, bonus_requests_used_today FROM users WHERE telegram_id=?",
            (user_id,),
        )
        row = await cursor.fetchone()
        if user_id in ADMIN_IDS:
            await db.commit()
            return True, "admin", 0, 0
        if not row:
            await db.rollback()
            return False, "free", 0, PLAN_LIMITS["free"]
        plan, expiry_raw, used, usage_date, bonus_requests, bonus_used = row
        if plan != "free":
            expiry = parse_plan_expiry(expiry_raw)
            if expiry is None or expiry <= datetime.now(timezone.utc):
                plan = "free"
                await db.execute(
                    "UPDATE users SET plan='free', plan_expires_at=NULL WHERE telegram_id=?",
                    (user_id,),
                )
        if usage_date != today:
            used = 0
            bonus_used = 0
        limit = PLAN_LIMITS.get(plan, PLAN_LIMITS["free"])
        if used >= limit:
            if bonus_requests <= 0:
                await db.commit()
                return False, plan, used, limit
            await db.execute(
                "UPDATE users SET bonus_requests=bonus_requests-1, bonus_requests_used_today=?, usage_date=? WHERE telegram_id=?",
                (bonus_used + 1, today, user_id),
            )
            await db.commit()
            return True, plan, used, limit
        used += 1
        await db.execute(
            "UPDATE users SET daily_requests=?, bonus_requests_used_today=?, usage_date=? WHERE telegram_id=?",
            (used, bonus_used, today, user_id),
        )
        await db.commit()
        return True, plan, used, limit


async def consume_pro_feature(user_id: int, feature: str):
    if feature not in {"images", "slides"}:
        return False, "unknown"
    today = datetime.now(timezone.utc).date().isoformat()
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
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
            expiry = parse_plan_expiry(expiry_raw)
            active_pro = bool(expiry and expiry > datetime.now(timezone.utc))
        if plan == "pro" and not active_pro:
            plan = "free"
            await db.execute(
                "UPDATE users SET plan='free', plan_expires_at=NULL WHERE telegram_id=?",
                (user_id,),
            )
        if feature == "slides" and not active_pro:
            await db.commit()
            return False, "free"
        active_plus = False
        if plan == "plus":
            expiry = parse_plan_expiry(expiry_raw)
            active_plus = bool(expiry and expiry > datetime.now(timezone.utc))
        limit = (
            (PRO_DAILY_IMAGES if active_pro else PLUS_DAILY_IMAGES if active_plus else FREE_DAILY_IMAGES)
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
        return True, "pro" if active_pro else "plus" if active_plus else "free"


async def refund_pro_feature(user_id: int, feature: str) -> None:
    """Restore a daily feature allowance when generation fails."""
    if user_id in ADMIN_IDS or feature not in {"images", "slides"}:
        return
    today = datetime.now(timezone.utc).date().isoformat()
    column = "daily_images" if feature == "images" else "daily_slides"
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        await db.execute(
            f"UPDATE users SET {column}=MAX(0, {column}-1) "
            "WHERE telegram_id=? AND usage_date=?",
            (user_id, today),
        )
        await db.commit()


async def create_credit_invoice(bot: Bot, user_id: int, pack: str):
    if pack not in STAR_PACKS:
        return False
    details = STAR_PACKS[pack]
    price = details["price"]
    payload = f"credits:{pack}:{user_id}:{secrets.token_hex(8)}"
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        await db.execute(
            "INSERT INTO payment_orders(payload, telegram_id, plan, amount, currency) VALUES (?, ?, ?, ?, ?)",
            (payload, user_id, pack, price, CURRENCY),
        )
        await db.commit()
    try:
        await bot.send_invoice(
            chat_id=user_id,
            title=f"NEXORA AI · {details['credits']} AI requests",
            description=f"One-time pack of {details['credits']} additional AI requests. No subscription.",
            payload=payload,
            provider_token="",
            currency=CURRENCY,
            prices=[LabeledPrice(label=f"{details['credits']} AI requests", amount=price)],
        )
        return True
    except Exception:
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("DELETE FROM payment_orders WHERE payload=? AND status='pending'", (payload,))
            await db.commit()
        raise


def store_keyboard(lang: str) -> InlineKeyboardMarkup:
    labels = {
        "ru": [("10 запросов · 10 ⭐", "credits_10"), ("30 запросов · 25 ⭐", "credits_30"), ("70 запросов · 50 ⭐", "credits_70"), ("150 запросов · 90 ⭐", "credits_150")],
        "en": [("10 requests · 10 ⭐", "credits_10"), ("30 requests · 25 ⭐", "credits_30"), ("70 requests · 50 ⭐", "credits_70"), ("150 requests · 90 ⭐", "credits_150")],
    }
    kb = InlineKeyboardBuilder()
    for label, pack in labels.get(lang, labels["ru"]):
        kb.button(text=label, callback_data=f"credits:{pack}")
    kb.button(text=("⬅️ Главное меню" if lang == "ru" else "⬅️ Main menu"), callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


async def create_invoice(bot: Bot, user_id: int, plan: str, lang: str):
    if plan not in PLAN_PRICES:
        return False
    price = PLAN_PRICES[plan]
    if price <= 0:
        return False
    payload = f"nexora:{plan}:{user_id}:{secrets.token_hex(8)}"
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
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
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("DELETE FROM payment_orders WHERE payload=? AND status='pending'", (payload,))
            await db.commit()
        raise


START_TEXT = {
    "ru": (
        "✦ <b>NEXORA AI</b>\n"
        "<i>Умный помощник для идей, учёбы и творчества</i>\n\n"
        "💬 <b>Чат</b> — вопросы и понятные объяснения\n"
        "✍️ <b>Тексты</b> — написать, улучшить, перевести\n"
        "🧪 <b>Учёба</b> — тесты, карточки и планы подготовки\n"
        "🎨 <b>Изображения</b> — создание по описанию\n"
        "📊 <b>Презентации</b> — PowerPoint в PRO\n\n"
        "<i>Выбери инструмент в меню или просто напиши, что нужно. Дополнительные запросы доступны за ⭐.</i>"
    ),
    "be": (
        "✦ <b>NEXORA AI</b>\n"
        "<i>Разумны памочнік для ідэй, вучобы і творчасці</i>\n\n"
        "💬 <b>Чат</b> — пытанні і зразумелыя тлумачэнні\n"
        "✍️ <b>Тэксты</b> — напісаць, палепшыць, перакласці\n"
        "🎨 <b>Выявы</b> — стварэнне паводле апісання\n"
        "📊 <b>Прэзентацыі</b> — PowerPoint у PRO\n\n"
        "<i>Абяры інструмент у меню або проста напішы, што трэба.</i>"
    ),
    "en": (
        "✦ <b>NEXORA AI</b>\n"
        "<i>Your assistant for ideas, learning and creativity</i>\n\n"
        "💬 <b>Chat</b> — questions and clear explanations\n"
        "✍️ <b>Writing</b> — create, improve and translate text\n"
        "🧪 <b>Learning</b> — quizzes, flashcards and study plans\n"
        "🎨 <b>Images</b> — generate from a description\n"
        "📊 <b>Presentations</b> — PowerPoint with PRO\n\n"
        "<i>Choose a tool below or simply tell me what you need. Extra requests are available with ⭐.</i>"
    ),
    "pl": (
        "✦ <b>NEXORA AI</b>\n"
        "<i>Asystent do pomysłów, nauki i kreatywności</i>\n\n"
        "💬 <b>Czat</b> — pytania i jasne wyjaśnienia\n"
        "✍️ <b>Teksty</b> — pisanie, poprawianie i tłumaczenie\n"
        "🎨 <b>Obrazy</b> — tworzenie na podstawie opisu\n"
        "📊 <b>Prezentacje</b> — PowerPoint w PRO\n\n"
        "<i>Wybierz narzędzie poniżej lub po prostu napisz, czego potrzebujesz.</i>"
    ),
}

def welcome_text(lang: str) -> str:
    return START_TEXT.get(lang, START_TEXT["ru"])


@dp.message(CommandStart())
async def start(message: Message):
    clear_pending_tool(message.from_user.id)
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
        await message.answer("Проверка не подтверждена. Используй /start и повтори попытку." if await get_language(message.from_user.id) == "ru" else "Verification was not confirmed. Use /start and try again.")
        return
    lang = await get_language(message.from_user.id)
    welcome = welcome_text(lang)
    await message.answer(
        "✅ <b>Проверка пройдена!</b>\n\n" + welcome,
        reply_markup=main_keyboard(lang),
        parse_mode="HTML",
    )


@dp.message(Command("help", "commands"))
async def help_command(message: Message):
    lang = await get_language(message.from_user.id)
    help_texts = {
        "ru": "<b>✦ NEXORA SUPER-КОМАНДЫ</b>\\n/start — главное меню\\n/help или /commands — список команд\\n/newchat — новый диалог\\n/chat — режим AI Chat\\n/writer — режим AI Writer\\n/calc выражение — калькулятор\\n/quiz — создать тест\\n/flashcards — учебные карточки\\n/studyplan — план обучения\\n/summarize — краткое содержание\\n/explain — объяснить тему\\n/ideas — генератор идей\\n/improve — улучшить текст\\n/image описание — создать изображение\\n/slides тема — презентация PowerPoint\\n/settings — настройки\\n/store — магазин Stars\\n/language — сменить язык\\n/rules — правила\\n/support — поддержка\\n\\nЗапусти учебную команду и отправь тему или текст следующим сообщением.",
        "en": "<b>✦ NEXORA SUPER COMMANDS</b>\\n/start — main menu\\n/help or /commands — command list\\n/newchat — new conversation\\n/chat — AI Chat mode\\n/writer — AI Writer mode\\n/calc expression — calculator\\n/quiz — create a quiz\\n/flashcards — study flashcards\\n/studyplan — study plan\\n/summarize — summarize text\\n/explain — explain a topic\\n/ideas — idea generator\\n/improve — improve text\\n/image description — generate an image\\n/slides topic — PowerPoint presentation\\n/settings — settings\\n/store — Stars store\\n/language — change language\\n/rules — usage rules\\n/support — support\\n\\nStart a study command, then send the topic or text in your next message.",
    }
    await message.answer(help_texts.get(lang, help_texts["ru"]), parse_mode="HTML")


@dp.message(Command("chat", "writer"))
async def mode_shortcut_command(message: Message):
    lang = await save_user(message.from_user)
    mode = (message.text or "").split(maxsplit=1)[0].split("@", 1)[0].lstrip("/").lower()
    selected = "writer" if mode == "writer" else "chat"
    clear_pending_tool(message.from_user.id)
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        await db.execute(
            "UPDATE users SET ai_mode=? WHERE telegram_id=?",
            (selected, message.from_user.id),
        )
        await db.commit()
    await message.answer(tr(lang, "writer_mode" if selected == "writer" else "chat_mode"))


@dp.message(Command("quiz", "flashcards", "studyplan", "summarize", "explain", "ideas", "improve"))
async def super_tool_command(message: Message):
    lang = await get_language(message.from_user.id)
    command = (message.text or "").split(maxsplit=1)[0].split("@", 1)[0].lstrip("/").lower()
    command_to_tool = {
        "quiz": "quiz",
        "flashcards": "flashcards",
        "studyplan": "study_plan",
        "summarize": "summary",
        "explain": "explain",
        "ideas": "ideas",
        "improve": "improve",
    }
    tool = command_to_tool.get(command)
    if not tool:
        return
    PENDING_TOOLS[message.from_user.id] = tool
    prompts = {
        "ru": {
            "quiz": "🧪 Напиши тему следующим сообщением — подготовлю тест с ответами.",
            "flashcards": "🗂 Напиши тему — создам учебные карточки.",
            "study_plan": "📅 Напиши предмет или учебную цель — составлю реалистичный план.",
            "summary": "📝 Отправь текст следующим сообщением — выделю главное.",
            "explain": "🧠 Напиши тему — объясню её простыми словами и на примере.",
            "ideas": "💡 Напиши тему — предложу 10 практичных идей.",
            "improve": "✨ Отправь текст — улучшу ясность и грамотность, сохранив смысл.",
        },
        "en": {
            "quiz": "🧪 Send a topic next — I'll create a quiz with answers.",
            "flashcards": "🗂 Send a topic — I'll create study flashcards.",
            "study_plan": "📅 Send a subject or goal — I'll make a realistic study plan.",
            "summary": "📝 Send the text next — I'll extract the key points.",
            "explain": "🧠 Send a topic — I'll explain it simply with an example.",
            "ideas": "💡 Send a topic — I'll suggest 10 practical ideas.",
            "improve": "✨ Send text — I'll improve clarity and grammar while preserving meaning.",
        },
    }
    await message.answer(prompts.get(lang, prompts["ru"])[tool])


@dp.message(Command("settings"))
async def settings_command(message: Message):
    lang = await save_user(message.from_user)
    row = await get_user(message.from_user.id)
    mode = row["ai_mode"] if row and row["ai_mode"] in {"chat", "writer"} else "chat"
    style = row["response_style"] if row and row["response_style"] in {"concise", "balanced", "detailed"} else "balanced"
    labels = {
        "ru": ("⚙️ <b>Настройки NEXORA</b>", "Текущий режим:"),
                "en": ("⚙️ <b>NEXORA settings</b>", "Current mode:"),
            }
    title, current = labels.get(lang, labels["ru"])
    mode_label = "AI Writer" if mode == "writer" else "AI Chat"
    style_names = {"ru": {"concise": "Кратко", "balanced": "Сбалансированно", "detailed": "Подробно"}, "en": {"concise": "Concise", "balanced": "Balanced", "detailed": "Detailed"}}
    style_label = style_names.get(lang, style_names["ru"])[style]
    style_line = "Стиль ответов:" if lang == "ru" else "Response style:"
    await message.answer(
        f"{title}\n{current} <b>{mode_label}</b>\n{style_line} <b>{style_label}</b>",
        reply_markup=settings_keyboard(mode, lang, style),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("settings:"))
async def settings_action(callback: CallbackQuery):
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    lang = await get_language(callback.from_user.id)

    if action == "style" and len(parts) == 3 and parts[2] in {"concise", "balanced", "detailed"}:
        style = parts[2]
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("UPDATE users SET response_style=? WHERE telegram_id=?", (style, callback.from_user.id))
            await db.commit()
        row = await get_user(callback.from_user.id)
        mode = row["ai_mode"] if row and row["ai_mode"] in {"chat", "writer"} else "chat"
        await callback.message.edit_text(settings_summary(mode, lang, style), reply_markup=settings_keyboard(mode, lang, style), parse_mode="HTML")
        style_names = {"ru": {"concise": "Кратко", "balanced": "Сбалансированно", "detailed": "Подробно"}, "en": {"concise": "Concise", "balanced": "Balanced", "detailed": "Detailed"}}
        await callback.answer(style_names.get(lang, style_names["ru"])[style])
        return

    if action == "profile":
        await callback.message.answer(await build_profile_text(callback.from_user.id, lang), parse_mode="HTML")
        await callback.answer()
        return

    if action == "home":
        clear_pending_tool(callback.from_user.id)
        await callback.message.answer(welcome_text(lang), reply_markup=main_keyboard(lang), parse_mode="HTML")
        await callback.answer()
        return

    if action == "mode" and len(parts) == 3 and parts[2] in {"chat", "writer"}:
        mode = parts[2]
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute(
                "UPDATE users SET ai_mode=? WHERE telegram_id=?",
                (mode, callback.from_user.id),
            )
            await db.commit()
        row = await get_user(callback.from_user.id)
        style = row["response_style"] if row and row["response_style"] in {"concise", "balanced", "detailed"} else "balanced"
        current_mode = row["ai_mode"] if row else mode
        await callback.message.edit_text(
            settings_summary(current_mode, lang, style),
            reply_markup=settings_keyboard(current_mode, lang, style),
            parse_mode="HTML",
        )
        updated_labels = {"ru": "Режим изменён", "en": "Mode updated"}
        await callback.answer(updated_labels.get(lang, updated_labels["ru"]))
        await callback.message.answer(tr(lang, "chat_mode" if mode == "chat" else "writer_mode"))
        return

    clear_text = {
        "ru": ("🧹 История диалогов очищена.", "Очистка отменена.", "Да, очистить", "Отмена", "Очистить сохранённую историю диалогов? Это действие нельзя отменить."),
                "en": ("🧹 Conversation history cleared.", "Clearing cancelled.", "Yes, clear", "Cancel", "Clear saved conversation history? This cannot be undone."),
            }
    cleared, cancelled, yes_label, no_label, confirm_text = clear_text.get(lang, clear_text["ru"])

    if action == "clear" and len(parts) == 3 and parts[2] == "confirm":
        await clear_history(callback.from_user.id)
        await callback.message.edit_text(cleared)
        await callback.answer()
        return

    if action == "clear" and len(parts) == 3 and parts[2] == "cancel":
        await callback.message.edit_text(cancelled)
        await callback.answer()
        return

    if action == "clear":
        kb = InlineKeyboardBuilder()
        kb.button(text=yes_label, callback_data="settings:clear:confirm")
        kb.button(text=no_label, callback_data="settings:clear:cancel")
        kb.adjust(2)
        await callback.message.answer(confirm_text, reply_markup=kb.as_markup())
        await callback.answer()
        return

    await callback.answer("Неизвестное действие" if lang == "ru" else "Unknown action", show_alert=True)


@dp.message(Command("language"))
async def language_command(message: Message):
    lang = await save_user(message.from_user)
    await message.answer(TEXTS[lang]["choose_language"], reply_markup=language_keyboard(lang))


@dp.message(Command("newchat"))
async def new_chat_command(message: Message):
    clear_pending_tool(message.from_user.id)
    await clear_history(message.from_user.id)
    lang = await get_language(message.from_user.id)
    await message.answer(tr(lang, "new_chat"))


@dp.message(Command("admin"))
async def admin_stats_command(message: Message):
    user_id = message.from_user.id
    lang = await get_language(user_id)
    if user_id not in ADMIN_IDS:
        await message.answer("Команда доступна только администраторам." if lang == "ru" else "This command is for administrators only.")
        return

    today = datetime.now(timezone.utc).date().isoformat()
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        cursor = await db.execute(
            "SELECT COUNT(*), SUM(CASE WHEN usage_date=? AND daily_requests>0 THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN plan='plus' AND plan_expires_at>? THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN plan='pro' AND plan_expires_at>? THEN 1 ELSE 0 END) FROM users",
            (today, datetime.now(timezone.utc).isoformat(), datetime.now(timezone.utc).isoformat()),
        )
        users_total, active_today, plus_active, pro_active = await cursor.fetchone()
        cursor = await db.execute("SELECT COALESCE(SUM(amount), 0), COUNT(*) FROM payments")
        stars_total, payments_total = await cursor.fetchone()
        cursor = await db.execute("SELECT COUNT(*) FROM payment_orders WHERE status='pending'")
        pending_orders = (await cursor.fetchone())[0]

    if lang == "ru":
        report = (
            "📊 <b>NEXORA · СТАТИСТИКА</b>\n\n"
            f"Пользователей: <b>{users_total or 0}</b>\n"
            f"Активны сегодня: <b>{active_today or 0}</b>\n"
            f"PLUS сейчас: <b>{plus_active or 0}</b>\n"
            f"PRO сейчас: <b>{pro_active or 0}</b>\n\n"
            f"Успешных платежей: <b>{payments_total or 0}</b>\n"
            f"Получено Stars: <b>{stars_total or 0} ⭐</b>\n"
            f"Ожидают оплаты: <b>{pending_orders}</b>\n"
            "<i>Статистика не раскрывает данные отдельных пользователей.</i>"
        )
    else:
        report = (
            "📊 <b>NEXORA · ADMIN STATS</b>\n\n"
            f"Users: <b>{users_total or 0}</b>\n"
            f"Active today: <b>{active_today or 0}</b>\n"
            f"PLUS subscriptions: <b>{plus_active or 0}</b>\n"
            f"PRO subscriptions: <b>{pro_active or 0}</b>\n\n"
            f"Successful payments: <b>{payments_total or 0}</b>\n"
            f"Stars received: <b>{stars_total or 0} ⭐</b>\n"
            f"Pending orders: <b>{pending_orders}</b>\n"
            "<i>No individual user data is shown.</i>"
        )
    await message.answer(report, parse_mode="HTML")


@dp.message(Command("store"))
async def store_command(message: Message):
    lang = await save_user(message.from_user)
    text = (
        "⭐ <b>NEXORA STARS STORE</b>\n\nПакеты запросов — разовая покупка без подписки. Купленные запросы используются после дневного лимита."
        if lang == "ru" else
        "⭐ <b>NEXORA STARS STORE</b>\n\nOne-time request packs, no subscription. Credits are used after your daily quota."
    )
    await message.answer(text, reply_markup=store_keyboard(lang), parse_mode="HTML")


@dp.message(Command("terms"))
async def terms_command(message: Message):
    lang = await get_language(message.from_user.id)
    await message.answer(tr(lang, "terms"))


RULES_TEXT = {
    "ru": "<b>Правила NEXORA AI</b>\n\n1. Используй бота законно и уважительно.\n2. Не отправляй пароли, коды подтверждения, платёжные данные и другую личную информацию.\n3. Не используй сервис для травли, обмана, угроз или создания опасного контента.\n4. Проверяй ответы ИИ: он может ошибаться.\n5. Не загружай материалы, на использование которых у тебя нет прав.\n6. Не пытайся перегружать сервис или обходить ограничения.\n7. Доступность функций и лимиты могут меняться.",
    "en": "<b>NEXORA AI Rules</b>\n\n1. Use the bot lawfully and respectfully.\n2. Do not send passwords, verification codes, payment details, or other sensitive personal data.\n3. Do not use the service for harassment, deception, threats, or dangerous content.\n4. Check AI responses; they may be wrong.\n5. Do not upload material you do not have rights to use.\n6. Do not overload the service or bypass limits.\n7. Features and limits may change.",
}


@dp.message(Command("rules"))
async def rules_command(message: Message):
    lang = await get_language(message.from_user.id)
    await message.answer(RULES_TEXT.get(lang, RULES_TEXT["ru"]), parse_mode="HTML")


@dp.message(Command("privacy"))
async def privacy_command(message: Message):
    lang = await get_language(message.from_user.id)
    privacy_texts = {
        "ru": (
            "<b>Данные и конфиденциальность</b>\n\n"
            "NEXORA сохраняет Telegram ID, имя пользователя (если указано), выбранный язык, "
            "настройки тарифа и техническую историю последних сообщений для работы контекста. "
            "История хранится в базе данных бота; команда /newchat удаляет сохранённый контекст диалогов.\n\n"
            "Текст запросов, изображения и аудио могут передаваться подключённым AI-провайдерам "
            "для выполнения запроса. Не отправляй пароли, коды подтверждения, платёжные данные "
            "или другую конфиденциальную информацию.\n\n"
            "Платёжные записи содержат идентификаторы операций, сумму и валюту для учёта и поддержки. "
            "По вопросам данных обратись через /support."
        ),
        "be": (
            "<b>Даныя і прыватнасць</b>\n\n"
            "NEXORA захоўвае Telegram ID, імя карыстальніка (калі ёсць), мову, звесткі пра тарыф "
            "і апошнія паведамленні для кантэксту. Каманда /newchat выдаляе захаваны кантэкст дыялогаў.\n\n"
            "Тэкст, выявы і аўдыё могуць перадавацца AI-правайдарам для апрацоўкі. Не дасылай паролі, "
            "коды пацвярджэння або плацежныя даныя. Па пытаннях даных: /support."
        ),
        "en": (
            "<b>Data and privacy</b>\n\n"
            "NEXORA stores your Telegram ID, optional username, selected language, plan information, "
            "and recent conversation messages to provide context. /newchat deletes saved conversation context.\n\n"
            "Your prompts, images, and audio may be sent to connected AI providers to process your request. "
            "Do not send passwords, verification codes, payment details, or other sensitive information.\n\n"
            "Payment records include transaction identifiers, amount, and currency for accounting and support. "
            "Contact /support with data questions."
        ),
        "pl": (
            "<b>Dane i prywatność</b>\n\n"
            "NEXORA przechowuje identyfikator Telegram, opcjonalną nazwę użytkownika, wybrany język, "
            "informacje o planie i ostatnie wiadomości potrzebne do zachowania kontekstu. /newchat usuwa zapisany kontekst rozmów.\n\n"
            "Wiadomości, obrazy i audio mogą być przekazywane dostawcom AI w celu realizacji żądania. "
            "Nie wysyłaj haseł, kodów weryfikacyjnych ani danych płatniczych.\n\n"
            "Dane płatności obejmują identyfikatory transakcji, kwotę i walutę. W sprawach danych użyj /support."
        ),
    }
    await message.answer(privacy_texts.get(lang, privacy_texts["ru"]), parse_mode="HTML")


@dp.message(Command("support"))
async def support_command(message: Message):
    lang = await get_language(message.from_user.id)
    contact = f"@{SUPPORT_USERNAME}" if SUPPORT_USERNAME else ("Контакт поддержки пока не настроен. По оплате используй /paysupport." if lang == "ru" else "Support contact is not configured yet. For payment issues, use /paysupport.")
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
    support = f"@{SUPPORT_USERNAME}" if SUPPORT_USERNAME else ("ответьте на это сообщение с описанием проблемы" if lang == "ru" else "reply to this message and describe the issue")
    await message.answer(tr(lang, "support", support=support))


@dp.callback_query(F.data.startswith("lang:"))
async def change_language(callback: CallbackQuery):
    lang = callback.data.split(":", 1)[1]
    if lang not in LANGUAGES:
        await callback.answer("Неизвестный язык" if await get_language(callback.from_user.id) == "ru" else "Unknown language", show_alert=True)
        return
    await save_user(callback.from_user, lang)
    t = TEXTS[lang]
    await callback.message.answer(t["language_saved"], reply_markup=main_keyboard(lang))
    await callback.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy_plan(callback: CallbackQuery, bot: Bot):
    plan = callback.data.split(":", 1)[1]
    if plan not in PLAN_PRICES:
        await callback.answer("Неизвестный тариф" if await get_language(callback.from_user.id) == "ru" else "Unknown plan", show_alert=True)
        return
    lang = await get_language(callback.from_user.id)
    price = PLAN_PRICES[plan]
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
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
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
        and (PLAN_PRICES.get(order[1]) == query.total_amount
             or STAR_PACKS.get(order[1], {}).get("price") == query.total_amount)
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
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            """SELECT telegram_id, plan, amount, currency, status
               FROM payment_orders WHERE payload=?""",
            (payload,),
        )
        order = await cursor.fetchone()
        existing = await db.execute(
            """SELECT telegram_id, amount, currency, payload
               FROM payments WHERE telegram_charge_id=? OR payload=?""",
            (charge_id, payload),
        )
        duplicate = await existing.fetchone()
        if duplicate:
            # A repeated Telegram update must never grant the plan twice.
            # Only acknowledge it as successful when every payment identifier
            # and ownership field matches the already-recorded transaction.
            same_payment = (
                duplicate[0] == message.from_user.id
                and duplicate[1] == payment.total_amount
                and duplicate[2] == payment.currency == CURRENCY
                and duplicate[3] == payload
            )
            if same_payment and payload.startswith("credits:"):
                await db.commit()
                lang = await get_language(message.from_user.id)
                await message.answer("⭐ Этот пакет уже был зачислен ранее." if lang == "ru" else "⭐ This pack was already credited.")
                return
            if same_payment:
                user_cursor = await db.execute(
                    "SELECT plan, plan_expires_at FROM users WHERE telegram_id=?",
                    (message.from_user.id,),
                )
                duplicate_user = await user_cursor.fetchone()
            else:
                duplicate_user = None
            await db.commit()
            if not same_payment or not duplicate_user:
                log.error("Conflicting duplicate payment update from user %s", message.from_user.id)
                await message.answer(
                    "Оплата найдена, но данные повторного уведомления не совпали. "
                    "Используй /paysupport для проверки."
                )
                return
            duplicate_plan = duplicate_user[0] or "free"
            duplicate_expiry = parse_plan_expiry(duplicate_user[1])
            if duplicate_plan not in PLAN_LABELS or duplicate_expiry is None:
                await message.answer(
                    "Платёж уже зарегистрирован. Если тариф не отображается, используй /paysupport."
                )
                return
            lang = await get_language(message.from_user.id)
            await message.answer(
                tr(
                    lang, "paid",
                    plan=PLAN_LABELS[duplicate_plan],
                    expires=duplicate_expiry.strftime("%Y-%m-%d %H:%M UTC"),
                ),
                reply_markup=main_keyboard(lang),
            )
            return
        if (not order or order[0] != message.from_user.id
                or order[2] != payment.total_amount
                or order[3] != payment.currency
                or payment.currency != CURRENCY
                or order[4] != "pending"
                or (PLAN_PRICES.get(order[1]) != payment.total_amount
                    and STAR_PACKS.get(order[1], {}).get("price") != payment.total_amount)):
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
        purchased_plan = order[1]
        if purchased_plan in STAR_PACKS:
            credits = STAR_PACKS[purchased_plan]["credits"]
            await db.execute(
                "UPDATE users SET bonus_requests=bonus_requests+? WHERE telegram_id=?",
                (credits, message.from_user.id),
            )
            await db.execute(
                "INSERT INTO payments(telegram_charge_id, payload, telegram_id, amount, currency) VALUES (?, ?, ?, ?, ?)",
                (charge_id, payload, message.from_user.id, payment.total_amount, payment.currency),
            )
            await db.execute("UPDATE payment_orders SET status='paid' WHERE payload=?", (payload,))
            await db.commit()
            lang = await get_language(message.from_user.id)
            await message.answer(
                f"⭐ Готово! Начислено {credits} дополнительных AI-запросов. Они появятся в профиле." if lang == "ru"
                else f"⭐ Done! {credits} extra AI requests have been added to your balance.",
                reply_markup=main_keyboard(lang),
            )
            return
        effective_plan = purchased_plan
        base = now
        current_expiry = parse_plan_expiry(expiry_raw)
        if current_expiry and current_expiry > now:
            base = current_expiry
            if PLAN_RANK.get(current_plan, 0) > PLAN_RANK[purchased_plan]:
                effective_plan = current_plan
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
            (effective_plan, expires_iso, message.from_user.id),
        )
        await db.commit()

    lang = await get_language(message.from_user.id)
    await message.answer(
        tr(lang, "paid", plan=PLAN_LABELS[effective_plan], expires=expires.strftime("%Y-%m-%d %H:%M UTC")),
        reply_markup=main_keyboard(lang),
    )


@dp.callback_query(F.data.startswith("menu:"))
async def menu_action(callback: CallbackQuery):
    lang = await get_language(callback.from_user.id)
    t = TEXTS[lang]
    action = callback.data.split(":", 1)[1]

    if action == "store":
        await callback.message.answer(
            "⭐ <b>NEXORA STARS STORE</b>\n\nПакеты запросов — разовая покупка без подписки. Купленные запросы используются после дневного лимита." if lang == "ru"
            else "⭐ <b>NEXORA STARS STORE</b>\n\nOne-time request packs, no subscription. Credits are used after your daily quota.",
            reply_markup=store_keyboard(lang), parse_mode="HTML",
        )
    elif action == "home":
        await callback.message.answer(
            welcome_text(lang),
            reply_markup=main_keyboard(lang),
            parse_mode="HTML",
        )
    elif action == "chat":
        clear_pending_tool(callback.from_user.id)
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("UPDATE users SET ai_mode='chat' WHERE telegram_id=?", (callback.from_user.id,))
            await db.commit()
        await callback.message.answer(tr(lang, "chat_mode"))
    elif action == "writer":
        clear_pending_tool(callback.from_user.id)
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("UPDATE users SET ai_mode='writer' WHERE telegram_id=?", (callback.from_user.id,))
            await db.commit()
        await callback.message.answer(tr(lang, "writer_mode"))
    elif action == "images":
        image_hint = "🎨 Чтобы создать картинку, отправь команду /image и описание, например: /image город будущего в стиле акварели. Дневной лимит зависит от тарифа." if lang == "ru" else "🎨 To create an image, send /image followed by a description, e.g. /image a watercolor city of the future. Daily limits depend on your plan."
        await callback.message.answer(image_hint)
    elif action == "tools":
        await callback.message.answer("🧰 Выбери AI-инструмент, затем отправь текст или тему." if lang == "ru" else "🧰 Choose an AI tool, then send text or a topic.", reply_markup=tools_keyboard(lang))
    elif action == "calculator":
        await callback.message.answer({"ru": "🧮 Отправь /calc выражение, например: /calc (125 + 75) * 1.2", "en": "🧮 Send /calc followed by an expression, e.g. /calc (125 + 75) * 1.2"}.get(lang, "🧮 /calc 2 + 2"))
    elif action == "translator":
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("UPDATE users SET ai_mode='writer' WHERE telegram_id=?", (callback.from_user.id,))
            await db.commit()
        await callback.message.answer({"ru": "🌍 Режим переводчика готов. Отправь текст и укажи язык перевода, например: «Переведи на английский: ...»", "en": "🌍 Translator mode is ready. Send text and name the target language, e.g. “Translate into Spanish: ...”"}.get(lang, "🌍 Send text and the target language."))
    elif action == "slides":
        slides_hint = "📊 Для презентации отправь: /slides тема презентации. Функция доступна в PRO." if lang == "ru" else "📊 To create a presentation, send: /slides presentation topic. Available with PRO."
        await callback.message.answer(slides_hint)
    elif action == "profile":
        await callback.message.answer(
            await build_profile_text(callback.from_user.id, lang),
            parse_mode="HTML",
        )
    elif action == "plans":
        await callback.message.answer(tr(lang, "plans"), reply_markup=plans_keyboard(lang), parse_mode="HTML")
    elif action == "language":
        await callback.message.answer(t["choose_language"], reply_markup=language_keyboard(lang))
    await callback.answer()



@dp.callback_query(F.data.startswith("credits:"))
async def buy_credit_pack(callback: CallbackQuery, bot: Bot):
    await save_user(callback.from_user)
    pack = callback.data.split(":", 1)[1]
    if pack not in STAR_PACKS:
        await callback.answer("Неизвестный пакет" if await get_language(callback.from_user.id) == "ru" else "Unknown pack", show_alert=True)
        return
    try:
        await create_credit_invoice(bot, callback.from_user.id, pack)
        await callback.answer()
    except Exception:
        log.exception("Could not create Stars credit invoice")
        await callback.answer("Не удалось создать счёт. Попробуй ещё раз." if await get_language(callback.from_user.id) == "ru" else "Could not create invoice. Please try again.", show_alert=True)


@dp.callback_query(F.data.startswith("tool:"))
async def choose_ai_tool(callback: CallbackQuery):
    lang = await get_language(callback.from_user.id)
    tool = callback.data.split(":", 1)[1]
    if tool not in TOOL_PROMPTS:
        await callback.answer("Unknown tool", show_alert=True)
        return
    PENDING_TOOLS[callback.from_user.id] = tool
    prompts = {
        "ru": {"summary": "📝 Отправь текст для краткого содержания.", "explain": "🧠 Напиши тему, которую нужно объяснить.", "ideas": "💡 Напиши тему для генерации идей.", "improve": "✨ Отправь текст, который нужно улучшить.", "quiz": "🧪 Напиши тему для теста.", "flashcards": "🗂 Напиши тему для карточек.", "study_plan": "📅 Напиши предмет или цель обучения."},
        "en": {"summary": "📝 Send the text to summarize.", "explain": "🧠 Send the topic you want explained.", "ideas": "💡 Send a topic for idea generation.", "improve": "✨ Send the text you want improved.", "quiz": "🧪 Send a topic for a quiz.", "flashcards": "🗂 Send a topic for flashcards.", "study_plan": "📅 Send a subject or learning goal."},
    }
    await callback.message.answer(prompts.get(lang, prompts["ru"])[tool])
    await callback.answer()


@dp.message(F.text.in_({label for values in TEXTS.values() for label in (values["chat"], values["images"], values["writer"], values["profile"], values["language"], values["rules"], values["support"], values["slides"], values["premium"], values["settings"], values["calculator"], values["translator"], values["tools"], values["store"])}))
async def reply_menu_action(message: Message):
    """Handle persistent Reply-keyboard buttons."""
    if not message.text:
        return
    lang = await get_language(message.from_user.id)
    t = TEXTS[lang]
    text = message.text.strip()

    if text == t["chat"]:
        clear_pending_tool(message.from_user.id)
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("UPDATE users SET ai_mode='chat' WHERE telegram_id=?", (message.from_user.id,))
            await db.commit()
        await message.answer(tr(lang, "chat_mode"), reply_markup=main_keyboard(lang))
    elif text == t["writer"]:
        clear_pending_tool(message.from_user.id)
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("UPDATE users SET ai_mode='writer' WHERE telegram_id=?", (message.from_user.id,))
            await db.commit()
        await message.answer(tr(lang, "writer_mode"), reply_markup=main_keyboard(lang))
    elif text == t["images"]:
        image_hint = "🎨 Чтобы создать картинку, отправь команду /image и описание, например: /image город будущего в стиле акварели. Дневной лимит зависит от тарифа." if lang == "ru" else "🎨 To create an image, send /image followed by a description, e.g. /image a watercolor city of the future. Daily limits depend on your plan."
        await message.answer(image_hint, reply_markup=main_keyboard(lang))
    elif text == t["tools"]:
        await message.answer("🧰 Выбери AI-инструмент, затем отправь текст или тему." if lang == "ru" else "🧰 Choose an AI tool, then send text or a topic.", reply_markup=tools_keyboard(lang))
    elif text == t["store"]:
        await message.answer(
            "⭐ <b>NEXORA STARS STORE</b>\n\nПакеты запросов — разовая покупка без подписки. Купленные запросы используются после дневного лимита." if lang == "ru"
            else "⭐ <b>NEXORA STARS STORE</b>\n\nOne-time request packs, no subscription. Credits are used after your daily quota.",
            reply_markup=store_keyboard(lang), parse_mode="HTML",
        )
    elif text == t["calculator"]:
        await message.answer({"ru": "🧮 Калькулятор NEXORA\nОтправь /calc выражение. Примеры:\n/calc 125 * 1.2\n/calc (500 - 80) / 4\n\nМожно также просто отправить арифметическое выражение.", "en": "🧮 NEXORA Calculator\nSend /calc followed by an expression. Examples:\n/calc 125 * 1.2\n/calc (500 - 80) / 4\n\nYou can also send a plain arithmetic expression."}.get(lang, "🧮 Use /calc 2 + 2"), reply_markup=main_keyboard(lang))
    elif text == t["translator"]:
        async with aiosqlite.connect(DB_PATH, timeout=15) as db:
            await db.execute("UPDATE users SET ai_mode='writer' WHERE telegram_id=?", (message.from_user.id,))
            await db.commit()
        await message.answer({"ru": "🌍 Переводчик включён. Отправь текст и укажи язык, на который перевести.", "en": "🌍 Translator is ready. Send the text and specify the target language."}.get(lang, "🌍 Translator is ready."), reply_markup=main_keyboard(lang))
    elif text == t["slides"]:
        slides_text = {
            "ru": "📊 Для презентации отправь: /slides тема презентации. Функция доступна в PRO.",
            "be": "📊 Каб стварыць прэзентацыю, адпраў: /slides тэма. Функцыя даступная ў PRO.",
            "en": "📊 To create a presentation, send: /slides presentation topic. Available with PRO.",
            "pl": "📊 Aby utworzyć prezentację, wyślij: /slides temat prezentacji. Dostępne w PRO.",
        }
        await message.answer(slides_text.get(lang, slides_text["ru"]), reply_markup=main_keyboard(lang))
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
    elif text == t["premium"]:
        await message.answer(tr(lang, "plans"), reply_markup=plans_keyboard(lang), parse_mode="HTML")
    elif text == t["settings"]:
        row = await get_user(message.from_user.id)
        mode = row["ai_mode"] if row and row["ai_mode"] in {"chat", "writer"} else "chat"
        style = row["response_style"] if row and row["response_style"] in {"concise", "balanced", "detailed"} else "balanced"
        settings_titles = {
            "ru": ("⚙️ <b>Настройки NEXORA</b>", "Текущий режим:", "Стиль ответов:"),
            "be": ("⚙️ <b>Налады NEXORA</b>", "Бягучы рэжым:", "Стыль адказаў:"),
            "en": ("⚙️ <b>NEXORA settings</b>", "Current mode:", "Response style:"),
            "pl": ("⚙️ <b>Ustawienia NEXORA</b>", "Aktualny tryb:", "Styl odpowiedzi:"),
        }
        title, current, style_title = settings_titles.get(lang, settings_titles["ru"])
        mode_label = "AI Writer" if mode == "writer" else "AI Chat"
        style_names = {"ru": {"concise": "Кратко", "balanced": "Сбалансированно", "detailed": "Подробно"}, "en": {"concise": "Concise", "balanced": "Balanced", "detailed": "Detailed"}}
        style_label = style_names.get(lang, style_names["ru"])[style]
        await message.answer(
            f"{title}\n{current} <b>{mode_label}</b>\n{style_title} <b>{style_label}</b>",
            reply_markup=settings_keyboard(mode, lang, style),
            parse_mode="HTML",
        )
    elif text == t["language"]:
        await message.answer(t["choose_language"], reply_markup=language_keyboard(lang))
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


@dp.message(Command("calc"))
async def calculator_command(message: Message):
    """Evaluate a safe arithmetic expression without sending it to an AI provider."""
    expression = (message.text or "").partition(" ")[2].strip()
    lang = await get_language(message.from_user.id)
    if not expression:
        hint = "Пример: /calc (125 + 75) * 1.2" if lang == "ru" else "Example: /calc (125 + 75) * 1.2"
        await message.answer("🧮 " + hint)
        return
    result = calculate_expression(expression)
    if result is None:
        error = "Не получилось вычислить. Используй обычные числа и знаки + − * / ( )." if lang == "ru" else "Could not calculate that. Use numbers and basic operators + - * / ( )."
        await message.answer("⚠️ " + error)
        return
    await message.answer(f"🧮 {expression} = {result}")


@dp.message(Command("image"))
async def image_generation_command(message: Message):
    lang = await get_language(message.from_user.id)
    prompt = (message.text or "").partition(" ")[2].strip()
    if not prompt:
        await message.answer("Напиши описание после команды, например: /image уютная библиотека в стиле акварели" if lang == "ru" else "Add a prompt after the command, e.g. /image a cozy watercolor library")
        return
    if not is_ai_configured("primary"):
        await message.answer(tr(lang, "ai_off"))
        return
    allowed, tier = await consume_pro_feature(message.from_user.id, "images")
    if not allowed:
        user_row = await get_user(message.from_user.id)
        active_plan, _ = await get_active_plan(user_row) if user_row else ("free", "—")
        daily_limit = {"free": FREE_DAILY_IMAGES, "plus": PLUS_DAILY_IMAGES, "pro": PRO_DAILY_IMAGES}[active_plan]
        await message.answer(
            (f"На сегодня лимит изображений исчерпан ({daily_limit} в день). Лимит обновится завтра."
             if lang == "ru" else f"Your daily image limit ({daily_limit}) has been reached. The limit resets tomorrow.")
        )
        return
    waiting = await message.answer("✨ <b>NEXORA AI</b>\n🎨 Создаю изображение по твоему описанию…" if lang == "ru" else "✨ <b>NEXORA AI</b>\n🎨 Generating your image…" , parse_mode="HTML")
    try:
        image_bytes = await generate_image(prompt)
        await message.answer_photo(BufferedInputFile(image_bytes, filename="nexora-image.jpg"))
        await waiting.delete()
    except Exception:
        log.exception("PRO image generation failed")
        await refund_pro_feature(message.from_user.id, "images")
        await waiting.edit_text("Не получилось создать изображение. Дневной лимит восстановлен. Попробуй изменить описание или повторить позже." if lang == "ru" else "Could not generate the image. Your daily allowance has been restored. Please revise the prompt or try again later.")


@dp.message(Command("slides"))
async def slides_generation_command(message: Message):
    lang = await get_language(message.from_user.id)
    topic = (message.text or "").partition(" ")[2].strip()
    if not topic:
        await message.answer("Напиши тему после команды, например: /slides Солнечная система" if lang == "ru" else "Add a topic after the command, e.g. /slides Solar System")
        return
    if not is_ai_configured("primary"):
        await message.answer(tr(lang, "ai_off"))
        return

    allowed, reason = await consume_pro_feature(message.from_user.id, "slides")
    if not allowed:
        if reason == "limit":
            await message.answer(f"Лимит PRO: {PRO_DAILY_SLIDES} презентации в день." if lang == "ru" else f"PRO limit: {PRO_DAILY_SLIDES} presentations per day.")
        else:
            await message.answer(
                ("Создание презентаций доступно только с активной подпиской PRO." if lang == "ru" else "Presentations require an active PRO subscription."),
                reply_markup=plans_keyboard(lang),
            )
        return

    waiting = await message.answer("Готовлю презентацию PowerPoint…" if lang == "ru" else "Preparing your PowerPoint presentation…")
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
            caption="Презентация готова." if lang == "ru" else "Your presentation is ready.",
        )
        await waiting.delete()
    except Exception:
        log.exception("PRO presentation generation failed")
        await refund_pro_feature(message.from_user.id, "slides")
        await waiting.edit_text(
            "Не получилось собрать презентацию. Дневной лимит восстановлен. Попробуй уточнить тему и повторить запрос."
            if lang == "ru" else "Could not build the presentation. Your daily allowance has been restored. Please refine the topic and try again."
        )


@dp.message(F.photo)
async def photo_handler(message: Message, bot: Bot):
    lang = await get_language(message.from_user.id)
    if not is_ai_configured("secondary"):
        await message.answer(tr(lang, "ai_off"))
        return

    photo = message.photo[-1]
    if photo.file_size and photo.file_size > 8 * 1024 * 1024:
        await message.answer("Фото слишком большое. Отправь изображение размером до 8 МБ." if lang == "ru" else "The image is too large. Please send an image under 8 MB.")
        return

    allowed, plan, used, limit = await consume_request(message.from_user.id)
    if not allowed:
        await message.answer(tr(lang, "limit"), reply_markup=plans_keyboard(lang))
        return

    waiting = await message.answer("🖼 Изучаю фотографию..." if lang == "ru" else "🖼 Analyzing your image...")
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
        await refund_request(message.from_user.id)
        await waiting.edit_text("Не получилось разобрать фото. Лимит восстановлен. Попробуй отправить более чёткое изображение." if lang == "ru" else "Could not analyze the image. Your request limit has been restored. Please try a clearer image.")


@dp.message(F.voice | F.audio)
async def audio_handler(message: Message, bot: Bot):
    lang = await get_language(message.from_user.id)
    if not is_ai_configured("secondary"):
        await message.answer(tr(lang, "ai_off"))
        return

    audio = message.voice or message.audio
    if audio.file_size and audio.file_size > 18 * 1024 * 1024:
        await message.answer("Аудиофайл слишком большой. Отправь запись до 18 МБ." if lang == "ru" else "The audio file is too large. Please send a recording under 18 MB.")
        return

    allowed, plan, used, limit = await consume_request(message.from_user.id)
    if not allowed:
        await message.answer(tr(lang, "limit"), reply_markup=plans_keyboard(lang))
        return

    waiting = await message.answer("🎧 Расшифровываю аудио..." if lang == "ru" else "🎧 Transcribing your audio...")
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
        await refund_request(message.from_user.id)
        await waiting.edit_text("Не получилось распознать аудио. Лимит восстановлен. Попробуй отправить запись ещё раз." if lang == "ru" else "Could not transcribe the audio. Your request limit has been restored. Please try again.")


@dp.message()
async def chat_fallback(message: Message, bot: Bot):
    if not message.text or message.text.startswith("/"):
        return
    lang = await get_language(message.from_user.id)
    calculation = calculate_expression(message.text)
    if calculation is not None:
        await message.answer(f"= {calculation}")
        return
    if not is_chat_configured():
        await message.answer(tr(lang, "ai_off"))
        return

    allowed, plan, used, limit = await consume_request(message.from_user.id)
    if not allowed:
        await message.answer(tr(lang, "limit"), reply_markup=plans_keyboard(lang))
        return

    row = await get_user(message.from_user.id)
    mode = row["ai_mode"] if row else "chat"
    await bot.send_chat_action(message.chat.id, "typing")
    waiting_text = {
        "ru": "✦ <b>NEXORA AI</b>\n⏳ Готовлю ответ…",
        "be": "✦ <b>NEXORA AI</b>\n⏳ Рыхтую адказ…",
        "en": "✦ <b>NEXORA AI</b>\n⏳ Preparing your answer…",
        "pl": "✦ <b>NEXORA AI</b>\n⏳ Przygotowuję odpowiedź…",
    }
    waiting = await message.answer(waiting_text.get(lang, waiting_text["ru"]), parse_mode="HTML")
    try:
        tool = PENDING_TOOLS.pop(message.from_user.id, None)
        prompt = TOOL_PROMPTS[tool] + message.text if tool else message.text
        style = row["response_style"] if row and row["response_style"] in {"concise", "balanced", "detailed"} else "balanced"
        style_instructions = {
            "concise": "Answer concisely. Prioritize essential information and avoid unnecessary detail.\n\n",
            "balanced": "Give a clear, balanced answer with enough explanation to be useful.\n\n",
            "detailed": "Give a thorough, well-structured answer. Explain steps and include examples when useful.\n\n",
        }
        prompt = style_instructions[style] + prompt
        answer = await generate_reply(message.from_user.id, prompt, mode=mode)
        await deliver_long_answer(message, waiting, answer)
    except AIConfigurationError:
        await refund_request(message.from_user.id)
        await waiting.edit_text(tr(lang, "ai_off"))
    except Exception:
        await refund_request(message.from_user.id)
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
