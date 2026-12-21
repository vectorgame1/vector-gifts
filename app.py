import asyncio
import hashlib
import hmac
import logging
import os
import json
import secrets
import io
import gzip
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl
from urllib.request import Request, urlopen
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from html import escape

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, MenuButtonDefault, Message, ReplyKeyboardMarkup, Update
from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request as FastAPIRequest, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, func, select, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("vector-gifts")

# Accept the legacy mixed-case key shown in the Render dashboard, while preferring the canonical name.
BOT_TOKEN = (os.getenv("BOT_TOKEN") or os.getenv("Bot_Token") or "").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip() or hashlib.sha256((BOT_TOKEN + ":vector-gifts-webhook").encode()).hexdigest()
WEBHOOK_BASE_URL = (os.getenv("WEBHOOK_BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or os.getenv("MINIAPP_URL", "https://vector-gifts.onrender.com")).strip().rstrip("/")
if WEBHOOK_BASE_URL.endswith("/miniapp"):
    WEBHOOK_BASE_URL = WEBHOOK_BASE_URL[:-8]
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
BOT_USERNAME = os.getenv("BOT_USERNAME", "vctorw").lstrip("@")
OWNER_ID = int(os.getenv("OWNER_ID", "6403424348") or "6403424348")
MINIAPP_URL = os.getenv("MINIAPP_URL", "https://vector-gifts.onrender.com").strip().rstrip("/")
if not MINIAPP_URL.endswith("/miniapp"):
    MINIAPP_URL += "/miniapp"
APP_ENV = os.getenv("APP_ENV", "development")
PIARFLOW_API_KEY = os.getenv("PIARFLOW_API_KEY", "").strip()
PIARFLOW_ENABLED = os.getenv("PIARFLOW_ENABLED", "true").lower() == "true"
PIARFLOW_API_URL = "https://piarflow.com/v1"
BOT_CUSTOM_EMOJI_ENABLED = os.getenv("BOT_CUSTOM_EMOJI_ENABLED", "false").lower() == "true"
CUSTOM_EMOJI_IDS = {
    "gift": ("🎁", "5877536313623711363"),
    "home": ("🏠", "5807868868886009920"),
    "success": ("✅", "5920052658743283381"),
    "cancel": ("❌", "5258226313285607065"),
    "diamond": ("💎", "5807465992363710697"),
    "star": ("⭐", "5874948844935974490"),
    "profile": ("👤", "5258362837411045098"),
    "users": ("👥", "5258513401784573443"),
    "coin": ("🪙", "5258368777350816286"),
    "sparkles": ("✨", "5877318502947229960"),
    "warning": ("!", "5258474669769497337"),
    "settings": ("⚙️", "5258420634785947640"),
}

def em(name: str) -> str:
    fallback, emoji_id = CUSTOM_EMOJI_IDS[name]
    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>' if BOT_CUSTOM_EMOJI_ENABLED else fallback

PIARFLOW_PENDING: dict[int, list[str]] = {}
SUPPORT_PENDING: set[int] = set()
# Temporary no-cost bootstrap mode: SQLite is ephemeral on Render and must not be used for important live data.
ALLOW_EPHEMERAL_DB = os.getenv("ALLOW_EPHEMERAL_DB", "false").lower() == "true"
DATA_READY = bool(os.getenv("DATABASE_URL")) or APP_ENV != "production" or ALLOW_EPHEMERAL_DB
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./vector_gifts.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+asyncpg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+asyncpg://", 1)
if DATABASE_URL.startswith("sqlite://") and not DATABASE_URL.startswith("sqlite+aiosqlite://"):
    DATABASE_URL = DATABASE_URL.replace("sqlite://", "sqlite+aiosqlite://", 1)

engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
Session = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    telegram_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str] = mapped_column(String(128), default="")
    language: Mapped[str] = mapped_column(String(2), default="ru")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class GiftItem(Base):
    __tablename__ = "gift_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="")
    stock: Mapped[int] = mapped_column(Integer, default=0)
    price_stars: Mapped[int] = mapped_column(Integer, default=13)
    image_url: Mapped[str] = mapped_column(String(1000), default="")
    telegram_gift_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    telegram_sticker_file_id: Mapped[str] = mapped_column(String(512), default="")
    telegram_sticker_format: Mapped[str] = mapped_column(String(16), default="static")
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class GiftRequest(Base):
    __tablename__ = "gift_requests"
    __table_args__ = (UniqueConstraint("telegram_id", "gift_id", name="uq_user_gift_request"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    gift_id: Mapped[int] = mapped_column(ForeignKey("gift_items.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    charged_stars: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class DailyBoxClaim(Base):
    __tablename__ = "daily_box_claims"
    __table_args__ = (UniqueConstraint("telegram_id", "day_key", name="uq_daily_box_user_day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    day_key: Mapped[str] = mapped_column(String(10), index=True)
    gift_id: Mapped[int] = mapped_column(ForeignKey("gift_items.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class BotSetting(Base):
    __tablename__ = "bot_settings"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(500), default="")


class GiveawayDelivery(Base):
    __tablename__ = "giveaway_deliveries"
    __table_args__ = (UniqueConstraint("chat_id", "giveaway_message_id", "winner_id", name="uq_giveaway_winner_delivery"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    chat_id: Mapped[int] = mapped_column(Integer, index=True)
    giveaway_message_id: Mapped[int] = mapped_column(Integer)
    winner_id: Mapped[int] = mapped_column(Integer, index=True)
    gift_id: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    error: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CaseProfile(Base):
    __tablename__ = "case_profiles"
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), primary_key=True)
    points: Mapped[int] = mapped_column(Integer, default=0)
    last_case_day: Mapped[str] = mapped_column(String(10), default="")


class ReferralAttribution(Base):
    __tablename__ = "referral_attributions"
    referred_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), primary_key=True)
    referrer_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CaseHistory(Base):
    __tablename__ = "case_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    prize: Mapped[str] = mapped_column(String(80))
    points_delta: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CaseDailyClaim(Base):
    __tablename__ = "case_daily_claims"
    __table_args__ = (UniqueConstraint("telegram_id", "day_key", name="uq_case_daily_user_day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    day_key: Mapped[str] = mapped_column(String(10), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TaskRewardClaim(Base):
    __tablename__ = "task_reward_claims"
    __table_args__ = (UniqueConstraint("telegram_id", "task_key", "day_key", name="uq_task_reward_claim"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    task_key: Mapped[str] = mapped_column(String(40))
    day_key: Mapped[str] = mapped_column(String(10), index=True)
    points: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CommunityGiveaway(Base):
    __tablename__ = "community_giveaways"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(180))
    winners_count: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(16), default="active")
    winners_json: Mapped[str] = mapped_column(String(4000), default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class GiveawayParticipant(Base):
    __tablename__ = "giveaway_participants"
    __table_args__ = (UniqueConstraint("giveaway_id", "telegram_id", name="uq_community_giveaway_participant"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    giveaway_id: Mapped[int] = mapped_column(ForeignKey("community_giveaways.id"), index=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


router = Router()
bot: Bot | None = None
WEBHOOK_ACTIVE = False
dp = Dispatcher()
dp.include_router(router)

TEXT = {
    "ru": {
        "welcome": "🎁 <b>VECTOR GIFTS</b> — автоматическая выдача подарков победителям розыгрышей.",
        "menu": "Выбери раздел:",
        "catalog": "🎁 <b>Каталог подарков</b>\nВыбери доступный подарок. Стоимость указана в очках. Администратор проверит заявку и наличие.",
        "empty": "Сейчас каталог пуст. Загляни позже!",
        "my": "📦 <b>Мои заявки</b>\n{items}",
        "none": "У тебя пока нет заявок.",
        "profile": "👤 <b>Профиль</b>\nID: <code>{id}</code>\nЯзык: {lang}\nЗаявок: {count}",
        "about": "VECTOR DROP — каталог подарков, ежедневные задания, коллекции и розыгрыши сообщества.",
        "language": "Выбери язык / Choose language:",
        "set": "Язык обновлён.",
        "requested": "Заявка отправлена администратору. Статус смотри в «Мои заявки».",
        "duplicate": "Ты уже отправлял заявку на этот подарок.",
        "unavailable": "Подарок сейчас недоступен.",
        "not_ready": "Сервис настраивается. Отправка заявок пока отключена."
    },
    "en": {
        "welcome": "Welcome to <b>VECTOR GIFTS</b> — a gift and collection catalog.",
        "menu": "Choose a section:",
        "catalog": "🎁 <b>Gift catalog</b>\nChoose an available item. The cost is shown in points. An admin reviews each request and checks availability.",
        "empty": "The catalog is empty right now. Check back later!",
        "my": "📦 <b>My requests</b>\n{items}",
        "none": "You have no requests yet.",
        "profile": "👤 <b>Profile</b>\nID: <code>{id}</code>\nLanguage: {lang}\nRequests: {count}",
        "about": "VECTOR DROP is a gift catalog with daily tasks, collections, and community giveaways.",
        "language": "Choose language / Выбери язык:",
        "set": "Language updated.",
        "requested": "Your request was sent to the admin. Check its status in My Requests.",
        "duplicate": "You have already requested this item.",
        "unavailable": "This item is currently unavailable.",
        "not_ready": "Setup in progress. Requests are temporarily disabled."
    }
}


def tr(lang: str, key: str) -> str:
    return TEXT.get(lang, TEXT["ru"]).get(key, TEXT["ru"][key])



def reply_main_keyboard(lang: str, telegram_id: int | None = None) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="🏠 Главное меню")]],
        resize_keyboard=True, is_persistent=True,
        input_field_placeholder="Открой главное меню VECTOR DROP"
    )


def miniapp_launch_keyboard(telegram_id: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🎁 Каталог", callback_data="catalog"),
         InlineKeyboardButton(text="📦 Мои заявки", callback_data="my")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data="profile"),
         InlineKeyboardButton(text="ℹ️ О проекте", callback_data="about")],
    ]
    if OWNER_ID and telegram_id == OWNER_ID:
        rows.append([InlineKeyboardButton(text="⚙️ Админ-панель", callback_data="admin_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_keyboard(lang: str, telegram_id: int | None = None) -> InlineKeyboardMarkup:
    # Compact, consistent black-and-gold themed navigation.
    rows = [
        [InlineKeyboardButton(text="🎁  КАТАЛОГ ПОДАРКОВ", callback_data="catalog")],
        [InlineKeyboardButton(text="🎲  КЕЙСЫ", callback_data="menu_case"),
         InlineKeyboardButton(text="📋  ЗАДАНИЯ", callback_data="menu_tasks")],
        [InlineKeyboardButton(text="⭐  БАЛАНС", callback_data="menu_balance"),
         InlineKeyboardButton(text="👥  ДРУЗЬЯ", callback_data="menu_ref")],
        [InlineKeyboardButton(text="📦  МОИ ЗАЯВКИ", callback_data="my"),
         InlineKeyboardButton(text="👤  ПРОФИЛЬ", callback_data="profile")],
        [InlineKeyboardButton(text="🏆  РОЗЫГРЫШИ", callback_data="menu_giveaways"),
         InlineKeyboardButton(text="🆘  ПОДДЕРЖКА", callback_data="menu_support")],
        [InlineKeyboardButton(text="✦  О ПРОЕКТЕ", callback_data="about")],
    ]
    if OWNER_ID and telegram_id == OWNER_ID:
        rows.append([InlineKeyboardButton(text="⚙️  АДМИН-ЦЕНТР", callback_data="admin_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def save_user(tg_user, language: str | None = None) -> User:
    async with Session() as session:
        user = await session.get(User, tg_user.id)
        if user is None:
            user = User(telegram_id=tg_user.id, username=tg_user.username,
                        first_name=tg_user.first_name or "", language=language or "ru")
            session.add(user)
        else:
            user.username = tg_user.username
            user.first_name = tg_user.first_name or user.first_name
            if language:
                user.language = language
        await session.commit()
        return user


START_ANIMATION_FILE_ID = "CgACAgIAAxkBAAICz2sj_revjawmEVJTZthCzPz7eOZNAALMtAACanYgSVK3pdUPg9YXPQQ"


@router.message(CommandStart())
async def start(message: Message):
    user = await save_user(message.from_user)
    payload = (message.text or "").split(maxsplit=1)
    if len(payload) == 2 and payload[1].startswith("ref_"):
        try:
            referrer_id = int(payload[1][4:])
            if referrer_id != user.telegram_id:
                async with Session() as session:
                    existing = await session.get(ReferralAttribution, user.telegram_id)
                    referrer = await session.get(User, referrer_id)
                    if existing is None and referrer is not None:
                        session.add(ReferralAttribution(referred_id=user.telegram_id, referrer_id=referrer_id))
                        profile = await session.get(CaseProfile, referrer_id)
                        if profile is None:
                            profile = CaseProfile(telegram_id=referrer_id, points=1)
                            session.add(profile)
                        else:
                            profile.points += 1
                        session.add(CaseHistory(telegram_id=referrer_id, prize="Бонус за приглашённого", points_delta=1))
                        await session.commit()
        except (ValueError, TypeError):
            pass
    welcome = (
        "🐻 <b>VECTOR DROP</b>\n"
        "<i>BLACK · GOLD · GIFTS</i>\n\n"
        "Добро пожаловать.\n"
        "Выбирай раздел в меню под этим сообщением.\n\n"
        "━━━━━━━━━━━━━━\n"
        "✦ Подарки и коллекции\n"
        "✦ Ежедневные активности\n"
        "✦ Задания и розыгрыши\n"
        "━━━━━━━━━━━━━━"
    )
    inline_menu = main_keyboard(user.language, user.telegram_id)
    reply_menu = reply_main_keyboard(user.language, user.telegram_id)
    try:
        await message.answer_animation(
            START_ANIMATION_FILE_ID,
            caption=welcome,
            reply_markup=inline_menu,
        )
    except Exception:
        log.exception("Could not send VECTOR DROP start animation; falling back to text")
        await message.answer(welcome, reply_markup=inline_menu)
    await message.answer("Нажми кнопку ниже, чтобы снова открыть разделы.", reply_markup=reply_menu)


async def check_required_subscriptions(user_id: int) -> bool:
    # Обязательные каналы временно отключены; новые добавим через настройки позже.
    return True


async def piarflow_post(path: str, payload: dict) -> dict:
    if not PIARFLOW_ENABLED or not PIARFLOW_API_KEY:
        raise RuntimeError("PiarFlow API key не настроен в Render.")

    def _send():
        request = Request(
            PIARFLOW_API_URL + path,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Authorization": f"Bearer {PIARFLOW_API_KEY}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=15) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            raise RuntimeError("PiarFlow временно не отвечает. Попробуй позже.") from exc

    result = await asyncio.to_thread(_send)
    if not isinstance(result, dict) or result.get("status") == "error":
        raise RuntimeError("PiarFlow вернул ошибку. Проверь подключение бота.")
    return result


async def piarflow_get_pending(user_id: int, chat_id: int) -> list[str]:
    if not PIARFLOW_API_KEY:
        return []
    result = await piarflow_post("/sponsors", {"user_id": user_id, "chat_id": chat_id, "max_sponsors": 5})
    links = []
    for sponsor in result.get("sponsors") or []:
        link = sponsor.get("link")
        if sponsor.get("status") == "unsubscribed" and isinstance(link, str) and link.startswith("https://"):
            links.append(link)
    PIARFLOW_PENDING[user_id] = links
    return links


async def piarflow_check_pending(user_id: int) -> tuple[bool, list[str]]:
    links = PIARFLOW_PENDING.get(user_id, [])
    if not links:
        return True, []
    result = await piarflow_post("/sponsors/check", {"user_id": user_id, "links": links})
    statuses = {item.get("link"): item.get("status") for item in (result.get("sponsors") or [])}
    unresolved = [link for link in links if statuses.get(link) not in {"subscribed", "not_counted"}]
    PIARFLOW_PENDING[user_id] = unresolved
    return not unresolved, unresolved


def sponsor_tasks_keyboard(links: list[str], callback_data: str = "check_case_subs") -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"Открыть спонсора {i + 1}", url=link)] for i, link in enumerate(links)]
    rows.append([InlineKeyboardButton(text="Проверить задания", callback_data=callback_data)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("case"))
async def open_free_case(message: Message, telegram_user=None):
    actor = telegram_user or message.from_user
    await save_user(actor)
    if PIARFLOW_ENABLED and PIARFLOW_API_KEY:
        try:
            sponsor_links = await piarflow_get_pending(actor.id, message.chat.id)
        except Exception as exc:
            log.warning("PiarFlow sponsor fetch failed: %s", exc)
            await message.answer("Сейчас не получилось загрузить задания. Попробуй ещё раз немного позже — прогресс не потеряется.")
            return
        if sponsor_links:
            await message.answer(
                "⭐ <b>Ещё один шаг до кейса</b>\n\nОткрой активные задания спонсоров. Когда закончишь, нажми «Проверить задания».",
                reply_markup=sponsor_tasks_keyboard(sponsor_links),
            )
            return
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        async with Session() as session:
            profile = await session.get(CaseProfile, actor.id)
            if profile is None:
                profile = CaseProfile(telegram_id=actor.id, points=0, last_case_day="")
                session.add(profile)
            if profile.last_case_day == today:
                await message.answer("⭐ <b>Сегодняшний кейс уже открыт</b>\n\nНовая попытка будет доступна завтра. Загляни в магазин или проверь свой баланс звёзд.")
                return
            session.add(CaseDailyClaim(telegram_id=actor.id, day_key=today))
            await session.flush()
            roll = __import__("random").random() * 100
            if roll < 79:
                prize, points = "Ничего", 0
            elif roll < 98:
                prize, points = "+1 очко", 1
            elif roll < 99:
                prize, points = "+5 очков", 5
            elif roll < 99.333333:
                prize, points = "Коллекционная карточка «Мишка»", 0
            elif roll < 99.666666:
                prize, points = "Коллекционная карточка «Ракета»", 0
            else:
                prize, points = "Коллекционная карточка «Алмаз»", 0
            profile.last_case_day = today
            profile.points += points
            session.add(CaseHistory(telegram_id=actor.id, prize=prize, points_delta=points))
            await session.commit()
            total = profile.points
    except IntegrityError:
        await message.answer("⭐ <b>Сегодняшний кейс уже открыт</b>\n\nОдна бесплатная попытка доступна раз в день. Возвращайся завтра.")
        return
    result_text = (
        f"⭐ <b>Результат VECTOR CASE</b>\n\n"
        f"Твоя награда: <b>{escape(prize)}</b>\n"
        f"Баланс: <b>💠 {total} очков</b>\n\n"
        "Следующий бесплатный кейс будет доступен завтра."
    )
    animation = await message.answer("🎁 <b>VECTOR CASE</b>\n\n◌ Проверяем капсулу…")
    try:
        await asyncio.sleep(0.22)
        await animation.edit_text("🎁 <b>VECTOR CASE</b>\n\n✨ Капсула открывается…")
        await asyncio.sleep(0.22)
        await animation.edit_text("🎁 <b>VECTOR CASE</b>\n\n⭐ Награда готова!")
        await asyncio.sleep(0.16)
        await animation.edit_text(result_text)
    except Exception:
        log.warning("Case reveal animation could not be completed for user %s", actor.id)
        await message.answer(result_text)


@router.callback_query(F.data == "check_case_subs")
async def recheck_case_subscriptions(callback: CallbackQuery):
    if not await check_required_subscriptions(callback.from_user.id):
        await callback.answer("Обязательные подписки на каналы сейчас отключены.", show_alert=True)
        return
    if PIARFLOW_ENABLED and PIARFLOW_API_KEY:
        try:
            completed, remaining = await piarflow_check_pending(callback.from_user.id)
            if not PIARFLOW_PENDING.get(callback.from_user.id):
                remaining = await piarflow_get_pending(callback.from_user.id, callback.message.chat.id)
                completed = not bool(remaining)
            if not completed and remaining:
                await callback.message.answer(
                    "Не все активные задания выполнены. Подпишись и проверь ещё раз.",
                    reply_markup=sponsor_tasks_keyboard(remaining),
                )
                await callback.answer("Есть незавершённые задания.", show_alert=True)
                return
        except Exception as exc:
            log.warning("PiarFlow sponsor check failed: %s", exc)
            await callback.answer("PiarFlow временно недоступен. Попробуй позже.", show_alert=True)
            return
    await callback.answer("Проверка пройдена!", show_alert=True)
    await callback.message.answer("✅ <b>Проверка пройдена</b>\n\nВсе условия выполнены. Отправь /case, чтобы открыть ежедневный кейс.")



@router.message(F.text == "🏠 Главное меню")
async def open_main_menu(message: Message):
    user = await save_user(message.from_user)
    caption = (
        "🐻 <b>VECTOR DROP</b>\n"
        "<i>BLACK · GOLD · GIFTS</i>\n\n"
        "Главное меню. Выбирай нужный раздел:"
    )
    try:
        await message.answer_animation(
            START_ANIMATION_FILE_ID,
            caption=caption,
            reply_markup=main_keyboard(user.language, user.telegram_id),
        )
    except Exception:
        log.exception("Main menu animation unavailable")
        await message.answer(caption, reply_markup=main_keyboard(user.language, user.telegram_id))


@router.callback_query(F.data == "menu")
async def callback_main_menu(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    caption = "🐻 <b>VECTOR DROP</b>\n<i>BLACK · GOLD · GIFTS</i>\n\nГлавное меню:"
    try:
        await callback.message.answer_animation(
            START_ANIMATION_FILE_ID,
            caption=caption,
            reply_markup=main_keyboard(user.language, user.telegram_id),
        )
    except Exception:
        log.exception("Menu animation unavailable")
        await callback.message.answer(caption, reply_markup=main_keyboard(user.language, user.telegram_id))
    await callback.answer()


@router.callback_query(F.data == "menu_case")
async def menu_case(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="🎲 <b>ЕЖЕДНЕВНЫЙ КЕЙС</b>\n🐻 Удачи! Бесплатное открытие доступно раз в день.")
    await callback.message.answer("Нажми кнопку ниже, чтобы открыть бесплатный кейс.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Открыть кейс", callback_data="menu_case_open")],
        [InlineKeyboardButton(text="← Главное меню", callback_data="menu")],
    ]))


@router.callback_query(F.data == "menu_case_open")
async def menu_case_open(callback: CallbackQuery):
    await callback.answer()
    await open_free_case(callback.message, callback.from_user)


@router.callback_query(F.data == "menu_tasks")
async def menu_tasks(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    async with Session() as session:
        cases = await session.scalar(select(func.count(CaseDailyClaim.id)).where(CaseDailyClaim.telegram_id == user.telegram_id)) or 0
        referrals = await session.scalar(select(func.count(ReferralAttribution.referred_id)).where(ReferralAttribution.referrer_id == user.telegram_id)) or 0
        delivered = await session.scalar(select(func.count(GiftRequest.id)).where(GiftRequest.telegram_id == user.telegram_id, GiftRequest.status == "delivered")) or 0
    await callback.answer()
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="📋 <b>ЗАДАНИЯ VECTOR DROP</b>\nВыполняй активности и собирай прогресс.")
    await callback.message.answer(
        f"🎁 Ежедневный кейс — открыто: <b>{cases}</b>\n👥 Приглашения — друзей: <b>{referrals}</b>\n🎀 Получение подарка — выдано: <b>{delivered}</b>\n\nПрогресс обновляется автоматически.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎲 Открыть кейс", callback_data="menu_case_open")],
            [InlineKeyboardButton(text="👥 Пригласить друга", callback_data="menu_ref")],
            [InlineKeyboardButton(text="← Главное меню", callback_data="menu")],
        ]),
    )


@router.callback_query(F.data == "menu_balance")
async def menu_balance(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    async with Session() as session:
        profile = await session.get(CaseProfile, user.telegram_id)
        referrals = await session.scalar(select(func.count(ReferralAttribution.referred_id)).where(ReferralAttribution.referrer_id == user.telegram_id)) or 0
    points = profile.points if profile else 0
    await callback.answer()
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="⭐ <b>ТВОЙ БАЛАНС</b>\n🐻 Твои накопления в VECTOR DROP.")
    await callback.message.answer(
        f"⭐ Звёзды: <b>{points}</b>\n👥 Приглашено друзей: <b>{referrals}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="👥 Пригласить друга", callback_data="menu_ref")],
            [InlineKeyboardButton(text="← Главное меню", callback_data="menu")],
        ]),
    )


@router.callback_query(F.data == "menu_ref")
async def menu_ref(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{user.telegram_id}"
    async with Session() as session:
        referrals = await session.scalar(select(func.count(ReferralAttribution.referred_id)).where(ReferralAttribution.referrer_id == user.telegram_id)) or 0
    await callback.answer()
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="👥 <b>ПРИГЛАШЕНИЯ</b>\n🐻 Поделись ссылкой с друзьями!")
    await callback.message.answer(
        f"Твоя ссылка:\n<code>{link}</code>\n\nПриглашено друзей: <b>{referrals}</b>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📤 Поделиться ссылкой", url=link)],
            [InlineKeyboardButton(text="← Главное меню", callback_data="menu")],
        ]),
    )


@router.callback_query(F.data == "menu_giveaways")
async def menu_giveaways(callback: CallbackQuery):
    async with Session() as session:
        active = (await session.scalars(select(CommunityGiveaway).where(CommunityGiveaway.status == "active").order_by(CommunityGiveaway.id.desc()).limit(10))).all()
    await callback.answer()
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="🏆 <b>РОЗЫГРЫШИ VECTOR DROP</b>\n🐻 Участвуй в бесплатных розыгрышах.")
    if not active:
        await callback.message.answer("Сейчас активных розыгрышей нет.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="← Главное меню", callback_data="menu")]]))
        return
    rows = [[InlineKeyboardButton(text=f"🎉 {g.title[:45]}", callback_data=f"giveaway_join:{g.id}")] for g in active]
    rows.append([InlineKeyboardButton(text="← Главное меню", callback_data="menu")])
    await callback.message.answer("Выбери розыгрыш для бесплатного участия:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data == "menu_support")
async def menu_support(callback: CallbackQuery):
    SUPPORT_PENDING.add(callback.from_user.id)
    await callback.answer()
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="🆘 <b>ПОДДЕРЖКА</b>\n🐻 Напиши, что случилось — поможем разобраться.")
    await callback.message.answer("Отправь следующим сообщением описание проблемы. Для отмены: /cancel.")


@router.message(Command("help"))
async def show_help(message: Message):
    await save_user(message.from_user)
    help_text = (
        "<b>VECTOR GIFTS — правила и механика</b>\n\n"
        "<b>🛍 Магазин и обмен</b>\n"
        "Открой каталог в Mini App, выбери подарок и проверь цену и наличие. При отправке заявки цена списывается с баланса. Администратор проверяет наличие: при одобрении резервируется одна единица; при отказе списанные Звёзды возвращаются. После фактической передачи администратор отмечает заявку как «Выдана».\n\n"
        "<b>🎁 Бесплатный ежедневный кейс</b>\n"
        "Одна бесплатная попытка в день по UTC. Обязательной подписки на каналы сейчас нет. Платного открытия нет. Вероятности: 79% — без награды; 19% — +1 Звезда; 1% — +5 Звёзд; 1% — коллекционная карточка (три вида с равными шансами внутри этой категории).\n\n"
        "<b>👥 Приглашения</b>\n"
        "За нового пользователя, впервые запустившего бота по твоей ссылке, начисляется +1 Звезда. За одного человека бонус начисляется только один раз; самоприглашение не засчитывается.\n\n"
        "<b>⭐ Звёзды</b>\n"
        "Это внутренние бонусные единицы проекта, не Telegram Stars и не деньги. Их нельзя продать, перевести или вывести.\n\n"
        "<b>📦 Статусы заявок</b>\n"
        "На рассмотрении → одобрена → выдана либо отклонена с возвратом списанных Звёзд.\n\n"
        "<b>Команды</b>\n"
        "/case — ежедневный кейс · /balance — баланс · /ref — ссылка приглашения · /support — поддержка · /cancel — отменить обращение."
    )
    if is_owner(message):
        help_text += "\n\n<b>Команды владельца</b>\n/admin — панель · /gifts — список Telegram Gifts · /setchannel — канал · /setgift — подарок · /autogift on|off — автовыдача."
    await message.answer(help_text, reply_markup=reply_main_keyboard("ru", message.from_user.id))


@router.message(Command("support"))
async def start_support(message: Message):
    if not message.from_user:
        return
    SUPPORT_PENDING.add(message.from_user.id)
    await message.answer(
        "? <b>Поддержка VECTOR GIFTS</b>\n\n"
        "Напиши одним сообщением, что произошло: укажи раздел бота и текст ошибки. "
        "Твоё сообщение будет переслано владельцу проекта для ответа. Не отправляй пароли, коды входа или платёжные данные.\n\n"
        "Чтобы отменить обращение, отправь /cancel."
    )


@router.message(Command("cancel"))
async def cancel_support(message: Message):
    if message.from_user and message.from_user.id in SUPPORT_PENDING:
        SUPPORT_PENDING.discard(message.from_user.id)
        await message.answer("Обращение отменено.", reply_markup=reply_main_keyboard("ru", message.from_user.id))
    else:
        await message.answer("Сейчас нет активного обращения.")


@router.message(F.text == "🆘 Поддержка")
async def support_menu_button(message: Message):
    await start_support(message)


@router.message(Command("balance"))
async def show_case_balance(message: Message):
    async with Session() as session:
        profile = await session.get(CaseProfile, message.from_user.id)
        points = profile.points if profile else 0
        invited = await session.scalar(select(func.count(ReferralAttribution.referred_id)).where(ReferralAttribution.referrer_id == message.from_user.id)) or 0
    await message.answer(f"💠 <b>ТВОЙ БАЛАНС</b>\n\nОчки: <b>{points}</b>\n👥 Приглашено друзей: <b>{invited}</b>")


@router.message(Command("tasks"))
async def show_tasks(message: Message):
    await save_user(message.from_user)
    today = datetime.now(timezone.utc).date().isoformat()
    async with Session() as session:
        claimed = await session.scalar(select(TaskRewardClaim.id).where(
            TaskRewardClaim.telegram_id == message.from_user.id,
            TaskRewardClaim.task_key == "daily_visit",
            TaskRewardClaim.day_key == today,
        ))
        invited = await session.scalar(select(func.count(ReferralAttribution.referred_id)).where(
            ReferralAttribution.referrer_id == message.from_user.id
        )) or 0
    daily_label = "✅ Получено сегодня" if claimed else "🎁 Награда: +1 очко"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Забрать ежедневную награду", callback_data="task_daily")],
        [InlineKeyboardButton(text="👥 Моя ссылка", callback_data="task_ref")],
    ])
    await message.answer(
        "📋 <b>ЗАДАНИЯ VECTOR DROP</b>\n\n"
        f"🌞 <b>Ежедневный визит</b> — {daily_label}\n"
        f"👥 <b>Пригласи друга</b> — приглашено: <b>{invited}</b>\n"
        "<i>За нового участника по твоей ссылке начисляется 1 очко.</i>",
        reply_markup=keyboard,
    )


@router.callback_query(F.data == "task_daily")
async def claim_daily_task(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        async with Session() as session:
            async with session.begin():
                existing = await session.scalar(select(TaskRewardClaim.id).where(
                    TaskRewardClaim.telegram_id == user.telegram_id,
                    TaskRewardClaim.task_key == "daily_visit",
                    TaskRewardClaim.day_key == today,
                ))
                if existing:
                    await callback.answer("Награда за сегодня уже получена.", show_alert=True)
                    return
                profile = await session.get(CaseProfile, user.telegram_id)
                if profile is None:
                    profile = CaseProfile(telegram_id=user.telegram_id, points=0, last_case_day="")
                    session.add(profile)
                profile.points += 1
                session.add(TaskRewardClaim(
                    telegram_id=user.telegram_id, task_key="daily_visit",
                    day_key=today, points=1,
                ))
                session.add(CaseHistory(
                    telegram_id=user.telegram_id, prize="Задание: ежедневный визит",
                    points_delta=1,
                ))
        await callback.answer("Начислено +1 очко!", show_alert=True)
        await callback.message.answer("🎁 Ежедневная награда получена: <b>+1 очко</b>. Новая будет завтра.")
    except IntegrityError:
        await callback.answer("Награда за сегодня уже получена.", show_alert=True)


@router.callback_query(F.data == "task_ref")
async def task_referral_link(callback: CallbackQuery):
    me = await bot.get_me() if bot else None
    if not me:
        await callback.answer("Бот временно недоступен.", show_alert=True)
        return
    link = f"https://t.me/{me.username}?start=ref_{callback.from_user.id}"
    await callback.answer()
    await callback.message.answer(f"👥 Твоя ссылка для приглашений:\n{link}")


@router.message(Command("ref"))
async def show_referral_link(message: Message):
    me = await bot.get_me() if bot else None
    if not me:
        await message.answer("Бот временно недоступен.")
        return
    link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    async with Session() as session:
        invited = await session.scalar(select(func.count(ReferralAttribution.referred_id)).where(ReferralAttribution.referrer_id == message.from_user.id)) or 0
    await message.answer(f"Твоя ссылка для приглашений:\n{link}\n\nПриглашено друзей: {invited}\nЗа каждого нового участника начисляется 1 очко.")


async def get_bot_setting(key: str, default: str = "") -> str:
    async with Session() as session:
        setting = await session.get(BotSetting, key)
        return setting.value if setting else default


async def set_bot_setting(key: str, value: str) -> None:
    async with Session() as session:
        setting = await session.get(BotSetting, key)
        if setting is None:
            session.add(BotSetting(key=key, value=value))
        else:
            setting.value = value
        await session.commit()


def is_owner(message: Message) -> bool:
    return bool(OWNER_ID and message.from_user and message.from_user.id == OWNER_ID)


@router.message(Command("admin"))
async def telegram_admin_panel(message: Message):
    if not is_owner(message):
        await message.answer("Эта панель доступна только владельцу бота.")
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Обзор и статистика", callback_data="admin_stats"),
         InlineKeyboardButton(text="👥 Пользователи", callback_data="admin_users")],
        [InlineKeyboardButton(text="🎁 Кейсы и задания", callback_data="admin_case"),
         InlineKeyboardButton(text="🏆 Розыгрыши", callback_data="admin_giveaway")],
        [InlineKeyboardButton(text="📢 Каналы и группы", callback_data="admin_subs"),
         InlineKeyboardButton(text="🔗 Рефералы", callback_data="admin_refs")],
        [InlineKeyboardButton(text="🎁 Каталог и заявки", callback_data="admin_catalog"),
         InlineKeyboardButton(text="📣 Рассылки", callback_data="admin_broadcast")],
        [InlineKeyboardButton(text="🛡 Модерация", callback_data="admin_moderation"),
         InlineKeyboardButton(text="⚙️ Настройки", callback_data="admin_settings")],
    ])
    await message.answer("🛠 <b>VECTOR GIFTS — админ-панель</b>\nВыбери раздел:", reply_markup=keyboard)


@router.message(F.text == "🛠 Админ-панель")
async def admin_panel_button(message: Message):
    await telegram_admin_panel(message)


@router.message(F.text == "🛍 Магазин")
async def shop_menu_button(message: Message):
    await save_user(message.from_user)
    await message.answer(
        "🎁 <b>Каталог VECTOR DROP</b>\\n\\nВыбери подарок из доступной коллекции. В карточке указаны стоимость и наличие. Перед отправкой заявки проверь баланс внутренних Звёзд. Статус заявки можно посмотреть в разделе «Мои заявки».",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎁 Показать каталог", callback_data="catalog")],
            [InlineKeyboardButton(text="📦 Мои заявки", callback_data="my")],
        ]),
    )


@router.message(F.text == "🎁 Ежедневный кейс")
async def case_menu_button(message: Message):
    await open_free_case(message)


@router.message(F.text == "💠 Мой баланс")
async def balance_menu_button(message: Message):
    await show_case_balance(message)


@router.message(F.text == "📋 Задания")
async def tasks_menu_button(message: Message):
    await show_tasks(message)


@router.message(F.text == "👥 Пригласить друга")
async def referral_menu_button(message: Message):
    await show_referral_link(message)


@router.callback_query(F.data.startswith("admin_"))
async def admin_panel_sections(callback: CallbackQuery):
    if not OWNER_ID or callback.from_user.id != OWNER_ID:
        await callback.answer("Нет доступа.", show_alert=True)
        return
    section = callback.data.removeprefix("admin_")
    if section == "case":
        text = ("🎁 <b>Бесплатный кейс</b>\nОдин кейс в день. Обязательной подписки на каналы сейчас нет.\n"
                "Текущие вероятности и призы пока заданы в коде; менять их можно после добавления отдельных настроек.")
    elif section == "subs":
        channel = await get_bot_setting("giveaway_channel_id", "не подключён")
        required = await get_bot_setting("required_channel", "не задан")
        text = f"📢 <b>Каналы и группы</b>\nКанал Telegram Gifts: <code>{escape(channel)}</code>\nКанал подписки: <code>{escape(required)}</code>\nПодключить: <code>/setchannel @channel</code>. Проверить права: <code>/checkchannel</code>."
    elif section == "refs":
        async with Session() as session:
            count = await session.scalar(select(func.count(ReferralAttribution.referred_id))) or 0
        text = f"👥 <b>Реферальная система</b>\nЗа каждого нового участника начисляется 1 очко.\nВсего приглашений: <b>{count}</b>."
    elif section == "giveaway":
        async with Session() as session:
            active = await session.scalar(select(func.count(CommunityGiveaway.id)).where(CommunityGiveaway.status == "active")) or 0
            finished = await session.scalar(select(func.count(CommunityGiveaway.id)).where(CommunityGiveaway.status == "completed")) or 0
        text = f"🏆 <b>Розыгрыши VECTOR DROP</b>\nАктивных: {active} · Завершённых: {finished}\n\nСоздать: <code>/newgiveaway 1 Название</code>\nЗавершить и выбрать победителей: <code>/drawgiveaway</code> или <code>/drawgiveaway ID</code>.\nУчастие бесплатное; один аккаунт — одна заявка."
    elif section == "users":
        async with Session() as session:
            users = (await session.execute(select(User.first_name, User.username, User.telegram_id).order_by(User.created_at.desc()).limit(12))).all()
            total = await session.scalar(select(func.count(User.telegram_id))) or 0
        lines = [f"• {escape(name or 'Без имени')} · @{escape(username)} · <code>{uid}</code>" if username else f"• {escape(name or 'Без имени')} · <code>{uid}</code>" for name, username, uid in users]
        text = "👥 <b>Последние пользователи</b>\nВсего: " + str(total) + "\n\n" + ("\n".join(lines) if lines else "Пользователей пока нет.")
    elif section == "catalog":
        async with Session() as session:
            gifts = await session.scalar(select(func.count(GiftItem.id))) or 0
            pending = await session.scalar(select(func.count(GiftRequest.id)).where(GiftRequest.status == "pending")) or 0
            all_requests = await session.scalar(select(func.count(GiftRequest.id))) or 0
        text = f"🎁 <b>Каталог и заявки</b>\nПодарков: {gifts}\nЗаявок всего: {all_requests}\nОжидают проверки: {pending}\nУправление подарками: /gifts. Заявки проверяются через веб-панель администратора."
    elif section == "broadcast":
        text = "📣 <b>Рассылки</b>\nЗапустить: <code>/broadcast</code>. Следующим сообщением отправь текст. Отмена: <code>/cancelbroadcast</code>. Результат покажет число доставленных сообщений."
    elif section in {"moderation", "settings"}:
        labels = {"moderation": "Модерация", "settings": "Настройки"}
        text = f"⚙️ <b>{labels[section]}</b>\nБезопасные базовые инструменты. Массовые блокировки и ручное изменение балансов пока не включены."
    else:
        async with Session() as session:
            users = await session.scalar(select(func.count(User.telegram_id))) or 0
            invited = await session.scalar(select(func.count(ReferralAttribution.referred_id))) or 0
            cases = await session.scalar(select(func.count(CaseHistory.id))) or 0
        text = f"📊 <b>Статистика</b>\nПользователей: {users}\nПриглашений: {invited}\nЗаписей истории: {cases}"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="← Админ-меню", callback_data="admin_home")]])
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data == "admin_home")
async def admin_panel_home(callback: CallbackQuery):
    if not OWNER_ID or callback.from_user.id != OWNER_ID:
        await callback.answer("Нет доступа.", show_alert=True)
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Обзор и статистика", callback_data="admin_stats"),
         InlineKeyboardButton(text="👥 Пользователи", callback_data="admin_users")],
        [InlineKeyboardButton(text="🎁 Кейсы и задания", callback_data="admin_case"),
         InlineKeyboardButton(text="🏆 Розыгрыши", callback_data="admin_giveaway")],
        [InlineKeyboardButton(text="📢 Каналы и группы", callback_data="admin_subs"),
         InlineKeyboardButton(text="🔗 Рефералы", callback_data="admin_refs")],
        [InlineKeyboardButton(text="🎁 Каталог и заявки", callback_data="admin_catalog"),
         InlineKeyboardButton(text="📣 Рассылки", callback_data="admin_broadcast")],
        [InlineKeyboardButton(text="🛡 Модерация", callback_data="admin_moderation"),
         InlineKeyboardButton(text="⚙️ Настройки", callback_data="admin_settings")],
    ])
    await callback.message.edit_text("🛠 <b>VECTOR GIFTS — админ-панель</b>\nВыбери раздел:", reply_markup=keyboard)
    await callback.answer()


@router.message(Command("gifts"))
async def list_available_gifts(message: Message):
    if not is_owner(message):
        await message.answer("Эта команда доступна только владельцу.")
        return
    if not bot:
        await message.answer("Бот ещё не подключён к Telegram.")
        return
    try:
        available = await bot.get_available_gifts()
        if not available.gifts:
            await message.answer("Telegram сейчас не вернул доступные подарки.")
            return
        lines = ["<b>Доступные Telegram Gifts</b>"]
        for gift in available.gifts:
            remaining = getattr(gift, "personal_remaining_count", None)
            suffix = f" · осталось у бота: {remaining}" if remaining is not None else ""
            lines.append(f"• <code>{escape(gift.id)}</code> — {gift.star_count} ⭐{suffix}")
        lines.append("\nВыбери ID и отправь: <code>/setgift ID</code>")
        await message.answer("\n".join(lines))
    except Exception as exc:
        log.exception("Could not list Telegram gifts")
        await message.answer(f"Не удалось получить список подарков: {escape(str(exc)[:250])}")


@router.message(Command("setchannel"))
async def configure_giveaway_channel(message: Message):
    if not is_owner(message):
        await message.answer("Эта команда доступна только владельцу.")
        return
    if not bot:
        await message.answer("Бот ещё не подключён к Telegram.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Использование: <code>/setchannel @имя_канала</code>")
        return
    try:
        chat = await bot.get_chat(parts[1].strip())
        member = await bot.get_chat_member(chat.id, bot.id)
        if member.status not in {"administrator", "creator"}:
            await message.answer("Сначала добавь бота администратором канала, затем повтори команду.")
            return
        await set_bot_setting("giveaway_channel_id", str(chat.id))
        await message.answer(f"✅ Канал подключён: <b>{escape(chat.title or str(chat.id))}</b>\nID: <code>{chat.id}</code>")
    except Exception as exc:
        log.exception("Could not configure giveaway channel")
        await message.answer(f"Не удалось подключить канал: {escape(str(exc)[:250])}")


@router.message(Command("checkchannel"))
async def check_giveaway_channel(message: Message):
    if not is_owner(message):
        await message.answer("Эта команда доступна только владельцу.")
        return
    channel_id = await get_bot_setting("giveaway_channel_id")
    if not channel_id or not bot:
        await message.answer("Канал не подключён. Сначала выполни /setchannel @имя_канала.")
        return
    try:
        chat = await bot.get_chat(int(channel_id))
        member = await bot.get_chat_member(chat.id, bot.id)
        is_admin = member.status in {"administrator", "creator"}
        can_post = getattr(member, "can_post_messages", None)
        status_text = "администратор" if is_admin else "не администратор"
        post_text = "право публикации есть" if can_post is True else ("право публикации отсутствует" if can_post is False else "право публикации отдельно не возвращено Telegram")
        await message.answer(f"📢 <b>Проверка канала</b>\n{escape(chat.title or str(chat.id))}\nБот: {status_text}\nПубликация: {post_text}")
    except Exception as exc:
        await message.answer(f"Не удалось проверить канал: {escape(str(exc)[:220])}")


@router.message(Command("setgift"))
async def configure_giveaway_gift(message: Message):
    if not is_owner(message):
        await message.answer("Эта команда доступна только владельцу.")
        return
    if not bot:
        await message.answer("Бот ещё не подключён к Telegram.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Использование: <code>/setgift ID</code>. Список: /gifts")
        return
    gift_id = parts[1].strip()
    try:
        available = await bot.get_available_gifts()
        selected = next((gift for gift in available.gifts if gift.id == gift_id), None)
        if selected is None:
            await message.answer("Такого ID нет в текущем списке Telegram. Проверь командой /gifts.")
            return
        await set_bot_setting("giveaway_gift_id", gift_id)
        await message.answer(f"✅ Подарок выбран: <code>{escape(gift_id)}</code> · {selected.star_count} ⭐ за отправку.")
    except Exception as exc:
        log.exception("Could not configure giveaway gift")
        await message.answer(f"Не удалось выбрать подарок: {escape(str(exc)[:250])}")


@router.message(Command("autogift"))
async def toggle_auto_gifts(message: Message):
    if not is_owner(message):
        await message.answer("Эта команда доступна только владельцу.")
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or parts[1].lower() not in {"on", "off"}:
        await message.answer("Использование: <code>/autogift on</code> или <code>/autogift off</code>")
        return
    if parts[1].lower() == "on":
        channel_id = await get_bot_setting("giveaway_channel_id")
        gift_id = await get_bot_setting("giveaway_gift_id")
        if not channel_id or not gift_id:
            await message.answer("Сначала настрой канал и подарок: /setchannel @канал, затем /setgift ID.")
            return
        await set_bot_setting("giveaway_auto_enabled", "true")
        await message.answer("● Автовыдача включена. После публичного завершения розыгрыша бот отправит выбранный подарок всем победителям.")
    else:
        await set_bot_setting("giveaway_auto_enabled", "false")
        await message.answer("Ⅱ Автовыдача выключена.")


@router.message(F.giveaway_winners)
async def process_giveaway_winners(message: Message):
    if not DATA_READY or not bot or not message.giveaway_winners:
        return
    if await get_bot_setting("giveaway_auto_enabled", "false") != "true":
        return
    channel_id = await get_bot_setting("giveaway_channel_id")
    gift_id = await get_bot_setting("giveaway_gift_id")
    if not channel_id or str(message.chat.id) != channel_id or not gift_id:
        return

    result = message.giveaway_winners
    winners = result.winners or []
    if not winners:
        if OWNER_ID:
            await bot.send_message(OWNER_ID, "! Telegram прислал итоги розыгрыша без публичного списка победителей. Подарки не отправлены.")
        return

    sent = 0
    failed = 0
    for winner in winners:
        async with Session() as session:
            delivery = await session.scalar(select(GiveawayDelivery).where(
                GiveawayDelivery.chat_id == message.chat.id,
                GiveawayDelivery.giveaway_message_id == result.giveaway_message_id,
                GiveawayDelivery.winner_id == winner.id
            ))
            if delivery and delivery.status == "sent":
                continue
            if delivery is None:
                delivery = GiveawayDelivery(
                    chat_id=message.chat.id,
                    giveaway_message_id=result.giveaway_message_id,
                    winner_id=winner.id,
                    gift_id=gift_id,
                    status="pending"
                )
                session.add(delivery)
            else:
                delivery.status = "pending"
                delivery.error = ""
                delivery.gift_id = gift_id
            await session.commit()
            delivery_id = delivery.id

        try:
            await bot.send_gift(
                user_id=winner.id,
                gift_id=gift_id,
                text="✨ Поздравляем! Это подарок за победу в розыгрыше VECTOR GIFTS."
            )
            async with Session() as session:
                delivery = await session.get(GiveawayDelivery, delivery_id)
                if delivery:
                    delivery.status = "sent"
                    delivery.error = ""
                    await session.commit()
            sent += 1
        except Exception as exc:
            log.exception("Automatic gift delivery failed for winner %s", winner.id)
            async with Session() as session:
                delivery = await session.get(GiveawayDelivery, delivery_id)
                if delivery:
                    delivery.status = "failed"
                    delivery.error = str(exc)[:500]
                    await session.commit()
            failed += 1

    if OWNER_ID:
        await bot.send_message(
            OWNER_ID,
            f"🎁 Итоги розыгрыша обработаны.\nОтправлено: <b>{sent}</b>\nОшибок: <b>{failed}</b>\nВсего победителей: <b>{len(winners)}</b>"
        )


BROADCAST_PENDING: set[int] = set()


@router.message(Command("newgiveaway"))
async def admin_create_community_giveaway(message: Message):
    if not is_owner(message):
        await message.answer("Эта команда доступна только владельцу.")
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3 or not parts[1].isdigit():
        await message.answer("Формат: <code>/newgiveaway 1 Название</code>. Участие бесплатное.")
        return
    winners_count, title = int(parts[1]), parts[2].strip()
    if not 1 <= winners_count <= 20 or not title or len(title) > 180:
        await message.answer("От 1 до 20 победителей; название — до 180 символов.")
        return
    async with Session() as session:
        giveaway = CommunityGiveaway(title=title, winners_count=winners_count, status="active")
        session.add(giveaway)
        await session.commit()
        await session.refresh(giveaway)
        giveaway_id = giveaway.id
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🎉 Участвовать", callback_data=f"giveaway_join:{giveaway_id}")
    ]])
    await message.answer(
        f"🏆 <b>{escape(title)}</b>\n\nУчастие бесплатное. Нажми кнопку ниже для регистрации.\nПобедителей: <b>{winners_count}</b>\nID: <code>{giveaway_id}</code>",
        reply_markup=keyboard,
    )
    await message.answer(f"Создан розыгрыш #{giveaway_id}. Завершить: <code>/drawgiveaway {giveaway_id}</code>.")


@router.callback_query(F.data.startswith("giveaway_join:"))
async def join_community_giveaway(callback: CallbackQuery):
    try:
        giveaway_id = int(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await callback.answer("Некорректный розыгрыш.", show_alert=True)
        return
    await save_user(callback.from_user)
    async with Session() as session:
        giveaway = await session.get(CommunityGiveaway, giveaway_id)
        if giveaway is None or giveaway.status != "active":
            await callback.answer("Регистрация закрыта.", show_alert=True)
            return
        existing = await session.scalar(select(GiveawayParticipant.id).where(
            GiveawayParticipant.giveaway_id == giveaway_id,
            GiveawayParticipant.telegram_id == callback.from_user.id,
        ))
        if existing:
            await callback.answer("Ты уже участвуешь!", show_alert=True)
            return
        session.add(GiveawayParticipant(giveaway_id=giveaway_id, telegram_id=callback.from_user.id))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            await callback.answer("Ты уже участвуешь!", show_alert=True)
            return
    await callback.answer("Готово! Ты зарегистрирован.", show_alert=True)


@router.message(Command("drawgiveaway"))
async def admin_draw_community_giveaway(message: Message):
    if not is_owner(message):
        await message.answer("Эта команда доступна только владельцу.")
        return
    parts = (message.text or "").split(maxsplit=1)
    async with Session() as session:
        if len(parts) == 2 and parts[1].isdigit():
            giveaway = await session.get(CommunityGiveaway, int(parts[1]))
        else:
            giveaway = await session.scalar(select(CommunityGiveaway).where(
                CommunityGiveaway.status == "active"
            ).order_by(CommunityGiveaway.id.desc()).limit(1))
        if giveaway is None or giveaway.status != "active":
            await message.answer("Активный розыгрыш не найден.")
            return
        participants = list((await session.scalars(select(GiveawayParticipant.telegram_id).where(
            GiveawayParticipant.giveaway_id == giveaway.id
        ))).all())
        if not participants:
            await message.answer("Участников пока нет. Розыгрыш оставлен активным.")
            return
        winners = secrets.SystemRandom().sample(participants, min(giveaway.winners_count, len(participants)))
        giveaway.status = "completed"
        giveaway.winners_json = json.dumps(winners)
        giveaway.closed_at = datetime.now(timezone.utc)
        title, giveaway_id, total = giveaway.title, giveaway.id, len(participants)
        await session.commit()
    for winner_id in winners:
        if bot:
            try:
                await bot.send_message(winner_id, f"🏆 Поздравляем! Ты выиграл в розыгрыше «{escape(title)}». Организатор свяжется с тобой.")
            except Exception:
                log.info("Could not notify giveaway winner %s", winner_id)
    await message.answer(
        f"🏆 <b>Итоги розыгрыша #{giveaway_id}</b>\n{escape(title)}\nУчастников: {total}\nПобедителей: {len(winners)}\n\n" +
        "\n".join(f"• <code>{winner_id}</code>" for winner_id in winners)
    )


@router.message(Command("broadcast"))
async def admin_start_broadcast(message: Message):
    if not is_owner(message):
        await message.answer("Эта команда доступна только владельцу.")
        return
    BROADCAST_PENDING.add(message.from_user.id)
    await message.answer("📣 Отправь следующим сообщением текст рассылки всем пользователям. Отмена: /cancelbroadcast.")


@router.message(Command("cancelbroadcast"))
async def admin_cancel_broadcast(message: Message):
    BROADCAST_PENDING.discard(message.from_user.id)
    await message.answer("Рассылка отменена.")


@router.message(F.text)
async def reply_menu_router(message: Message):
    if message.from_user and message.from_user.id in BROADCAST_PENDING:
        if not is_owner(message):
            BROADCAST_PENDING.discard(message.from_user.id)
            return
        content = (message.text or "").strip()
        if not content:
            await message.answer("Нужен текст. Попробуй ещё раз или /cancelbroadcast.")
            return
        BROADCAST_PENDING.discard(message.from_user.id)
        async with Session() as session:
            user_ids = list((await session.scalars(select(User.telegram_id))).all())
        sent = failed = 0
        await message.answer(f"Начинаю рассылку для {len(user_ids)} пользователей…")
        for user_id in user_ids:
            try:
                await bot.send_message(user_id, escape(content))
                sent += 1
            except Exception:
                failed += 1
            await asyncio.sleep(0.05)
        await message.answer(f"Рассылка завершена. Доставлено: {sent}. Не доставлено: {failed}.")
        return
    if not message.from_user or not message.text:
        return
    text_value = message.text.strip()
    user = await save_user(message.from_user)
    if message.from_user.id in SUPPORT_PENDING:
        SUPPORT_PENDING.discard(message.from_user.id)
        if not OWNER_ID or not bot:
            await message.answer("Поддержка временно недоступна. Попробуй позже.")
            return
        username = f"@{message.from_user.username}" if message.from_user.username else "не указан"
        ticket = (
            "? <b>Новое обращение VECTOR GIFTS</b>\n"
            f"Пользователь: {escape(message.from_user.full_name or 'Без имени')}\n"
            f"Username: {escape(username)}\n"
            f"Telegram ID: <code>{message.from_user.id}</code>\n\n"
            f"{escape(text_value)}"
        )
        try:
            await bot.send_message(OWNER_ID, ticket)
            await message.answer("✅ Обращение отправлено владельцу проекта. Ответ придёт сюда, если он сможет связаться с тобой.")
        except Exception:
            log.exception("Could not forward support ticket from user %s", message.from_user.id)
            await message.answer("Не удалось отправить обращение. Попробуй ещё раз через /support.")
        return
    if text_value in {"📊 Статус выдачи", "📊 Giveaway status"}:
        channel_id = await get_bot_setting("giveaway_channel_id", "не подключён")
        gift_id = await get_bot_setting("giveaway_gift_id", "не выбран")
        enabled = await get_bot_setting("giveaway_auto_enabled", "false") == "true"
        status_text = (
            "📊 <b>Статус VECTOR GIFTS</b>\n"
            f"Канал: <code>{escape(channel_id)}</code>\n"
            f"Подарок: <code>{escape(gift_id)}</code>\n"
            f"Автовыдача: {'● включена' if enabled else '○ выключена'}"
        )
        await message.answer(status_text, reply_markup=reply_main_keyboard(user.language, user.telegram_id))
    elif text_value in {"i Помощь", "i Help"}:
        await message.answer(
            "Бот автоматически выдаёт выбранный Telegram Gift победителям публичного розыгрыша в подключённом канале.\n\n"
            "Владелец: /gifts → /setchannel @канал → /setgift ID → /autogift on.\n"
            "Бот должен быть администратором канала. Список победителей должен быть публичным."
            if user.language == "ru" else
            "The bot automatically sends the selected Telegram Gift to winners of a public giveaway in the connected channel.\n\n"
            "Owner: /gifts → /setchannel @channel → /setgift ID → /autogift on.\n"
            "The bot must be a channel admin and winners must be public.",
            reply_markup=reply_main_keyboard(user.language, user.telegram_id)
        )
    elif text_value == "🎁 Доступные подарки" and is_owner(message):
        await list_available_gifts(message)
    elif text_value == "⚙️ Настройки выдачи" and is_owner(message):
        await message.answer(
            "⚙️ <b>Настройка авто-выдачи</b>\n"
            "1. Добавь бота администратором в канал.\n"
            "2. /gifts — выбери ID подарка.\n"
            "3. /setchannel @имя_канала\n"
            "4. /setgift ID\n"
            "5. /autogift on — включить автоматическую выдачу.\n\n"
            "Для остановки: /autogift off.",
            reply_markup=reply_main_keyboard(user.language, user.telegram_id)
        )


@router.callback_query(F.data == "language")
async def language_menu(callback: CallbackQuery):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🇷🇺 Русский", callback_data="set_ru"),
        InlineKeyboardButton(text="🇬🇧 English", callback_data="set_en")
    ]])
    await callback.message.edit_text(TEXT["ru"]["language"], reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data.in_({"set_ru", "set_en"}))
async def language_set(callback: CallbackQuery):
    lang = "ru" if callback.data == "set_ru" else "en"
    await save_user(callback.from_user, lang)
    await callback.message.edit_text(tr(lang, "set"), reply_markup=main_keyboard(lang, callback.from_user.id))
    await callback.answer()


@router.callback_query(F.data == "catalog")
async def catalog(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="🎁 <b>КАТАЛОГ ПОДАРКОВ</b>\n🐻 Выбирай подарок из коллекции.")
    async with Session() as session:
        items = (await session.scalars(select(GiftItem).where(GiftItem.active.is_(True), GiftItem.stock > 0).order_by(GiftItem.id))).all()
    if not items:
        await callback.message.edit_text(tr(user.language, "empty"), reply_markup=main_keyboard(user.language))
    else:
        rows = [[InlineKeyboardButton(text=f"🎁 {item.title} · {item.price_stars} ⭐", callback_data=f"gift_{item.id}")] for item in items]
        rows.append([InlineKeyboardButton(text="← Меню" if user.language == "ru" else "← Menu", callback_data="menu")])
        await callback.message.edit_text(tr(user.language, "catalog"), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("gift_"))
async def gift_detail(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="🎁 <b>КАРТОЧКА ПОДАРКА</b>\n🐻 Изучи детали перед оформлением заявки.")
    try:
        gift_id = int(callback.data.split("_", 1)[1])
    except ValueError:
        await callback.answer()
        return
    async with Session() as session:
        item = await session.get(GiftItem, gift_id)
    if not item or not item.active or item.stock <= 0:
        await callback.answer(tr(user.language, "unavailable"), show_alert=True)
        return
    text = f"🎁 <b>{escape(item.title)}</b>\n{escape(item.description)}\n\nЦена обмена: <b>{item.price_stars} ⭐</b>\nДоступно: {item.stock}" if user.language == "ru" else f"🎁 <b>{escape(item.title)}</b>\n{escape(item.description)}\n\nPrice: <b>{item.price_stars} ⭐</b>\nAvailable: {item.stock}"
    label = f"Обменять за {item.price_stars} ⭐" if user.language == "ru" else f"Exchange for {item.price_stars} ⭐"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=f"request_{item.id}")],
        [InlineKeyboardButton(text="← Каталог" if user.language == "ru" else "← Catalog", callback_data="catalog")]
    ])
    await callback.message.edit_text(text, reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data.startswith("request_"))
async def request_gift(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    if not DATA_READY:
        await callback.answer(tr(user.language, "not_ready"), show_alert=True)
        return
    try:
        gift_id = int(callback.data.split("_", 1)[1])
    except ValueError:
        await callback.answer()
        return
    try:
        async with Session() as session:
            async with session.begin():
                item = await session.scalar(select(GiftItem).where(GiftItem.id == gift_id).with_for_update())
                if not item or not item.active or item.stock <= 0:
                    raise HTTPException(status_code=409, detail=tr(user.language, "unavailable"))
                profile = await session.scalar(select(CaseProfile).where(CaseProfile.telegram_id == user.telegram_id).with_for_update())
                balance = profile.points if profile else 0
                if balance < item.price_stars:
                    raise HTTPException(status_code=409, detail=f"Недостаточно Звёзд: нужно {item.price_stars}, доступно {balance}.")
                existing = await session.scalar(select(GiftRequest).where(
                    GiftRequest.telegram_id == user.telegram_id, GiftRequest.gift_id == item.id
                ).with_for_update())
                if existing and existing.status != "rejected":
                    raise HTTPException(status_code=409, detail=tr(user.language, "duplicate"))
                if profile is None:
                    raise HTTPException(status_code=409, detail="На балансе недостаточно Звёзд.")
                profile.points -= item.price_stars
                session.add(CaseHistory(telegram_id=user.telegram_id, prize=f"Обмен: {item.title}", points_delta=-item.price_stars))
                if existing:
                    existing.status = "pending"
                    existing.charged_stars = item.price_stars
                    existing.created_at = datetime.now(timezone.utc)
                    request_id = existing.id
                else:
                    req = GiftRequest(telegram_id=user.telegram_id, gift_id=item.id, status="pending", charged_stars=item.price_stars)
                    session.add(req)
                    await session.flush()
                    request_id = req.id
                item_title = item.title
                price = item.price_stars
        result = tr(user.language, "requested")
    except HTTPException as exc:
        await callback.answer(str(exc.detail), show_alert=True)
        return
    except IntegrityError:
        await callback.answer(tr(user.language, "duplicate"), show_alert=True)
        return
    if bot and OWNER_ID:
        try:
            await bot.send_message(OWNER_ID, f"🎁 <b>Новая заявка на обмен</b>\nЗаявка #{request_id}\nПользователь: <code>{user.telegram_id}</code>\nПодарок: {escape(item_title)}\nСписано: ⭐ {price}")
        except Exception:
            log.warning("Could not notify owner about exchange request %s", request_id)
    await callback.message.edit_text(result + f"\n\nСписано: ⭐ {price}\nНомер заявки: #{request_id}", reply_markup=main_keyboard(user.language))
    await callback.answer("Обмен оформлен.")


@router.callback_query(F.data == "my")
async def my_requests(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="📦 <b>МОИ ЗАЯВКИ</b>\n🐻 Здесь статусы твоих запросов.")
    async with Session() as session:
        rows = (await session.execute(
            select(GiftRequest, GiftItem).join(GiftItem, GiftItem.id == GiftRequest.gift_id)
            .where(GiftRequest.telegram_id == user.telegram_id).order_by(GiftRequest.created_at.desc()).limit(20)
        )).all()
    if rows:
        status_ru = {"pending": "на рассмотрении", "approved": "одобрена", "rejected": "отклонена", "delivered": "выдана"}
        status_en = {"pending": "pending", "approved": "approved", "rejected": "rejected", "delivered": "delivered"}
        lines = [f"• {escape(item.title)} — {status_ru.get(req.status, req.status) if user.language == 'ru' else status_en.get(req.status, req.status)}" for req, item in rows]
        items = "\n".join(lines)
    else:
        items = tr(user.language, "none")
    await callback.message.edit_text(tr(user.language, "my").format(items=items), reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "profile")
async def profile(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="👤 <b>ТВОЙ ПРОФИЛЬ</b>\n🐻 Личная коллекция и активность.")
    async with Session() as session:
        count = await session.scalar(select(func.count(GiftRequest.id)).where(GiftRequest.telegram_id == user.telegram_id)) or 0
    lang = "Русский" if user.language == "ru" else "English"
    await callback.message.edit_text(tr(user.language, "profile").format(id=user.telegram_id, lang=lang, count=count),
                                     reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "about")
async def about(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.answer_animation(START_ANIMATION_FILE_ID, caption="ℹ️ <b>О VECTOR DROP</b>\n🐻 Подарки и активности в Telegram.")
    await callback.message.edit_text(tr(user.language, "about"), reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "menu")
async def menu(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.edit_text(tr(user.language, "menu"), reply_markup=main_keyboard(user.language))
    await callback.answer()




def verify_webapp_init_data(init_data: str) -> dict:
    if not BOT_TOKEN or not init_data:
        raise HTTPException(status_code=401, detail="Открой приложение через Telegram-бота.")
    values = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = values.pop("hash", "")
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    check = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
    expected = hmac.new(secret_key, check.encode(), hashlib.sha256).hexdigest()
    if not received_hash or not hmac.compare_digest(expected, received_hash):
        raise HTTPException(status_code=401, detail="Недействительная сессия Telegram.")
    try:
        auth_date = int(values.get("auth_date", "0"))
        tg_user = json.loads(values.get("user", "{}"))
    except (ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=401, detail="Некорректные данные Telegram.")
    if not auth_date or time.time() - auth_date > 86400 or auth_date > time.time() + 60:
        raise HTTPException(status_code=401, detail="Сессия истекла. Открой приложение заново.")
    if not isinstance(tg_user, dict) or not isinstance(tg_user.get("id"), int):
        raise HTTPException(status_code=401, detail="Пользователь Telegram не найден.")
    return tg_user


async def miniapp_user(x_telegram_init_data: str = Header(default="", alias="X-Telegram-Init-Data")):
    return verify_webapp_init_data(x_telegram_init_data)


def require_miniapp_owner(tg_user: dict):
    if not OWNER_ID or tg_user.get("id") != OWNER_ID:
        raise HTTPException(status_code=403, detail="Доступ запрещён.")
    return tg_user


class MiniAppGiftPayload(BaseModel):
    id: int | None = None
    title: str
    description: str = ""
    price_stars: int = 13
    stock: int = 0
    image_url: str = ""
    active: bool = True


class MiniAppRequestPayload(BaseModel):
    gift_id: int

class MiniAppStatusPayload(BaseModel):
    status: str


MINIAPP_HTML = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#0b0b0c"><link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 64 64%27%3E%3Crect width=%2764%27 height=%2764%27 rx=%2712%27 fill=%27%230b0b0c%27/%3E%3Cpath d=%27M14 46 27 17h10l13 29H38l-6-15-6 15z%27 fill=%27%23c5a15b%27/%3E%3C/svg%3E"><title>VECTOR GIFTS</title><script src="https://telegram.org/js/telegram-web-app.js"></script><script src="https://cdnjs.cloudflare.com/ajax/libs/lottie-web/5.12.2/lottie.min.js" onerror="this.onerror=null;this.src='https://unpkg.com/lottie-web@5.12.2/build/player/lottie.min.js'"></script>
<style>
:root{color-scheme:dark;--bg:#090a0d;--panel:#15171c;--panel2:#1d2026;--line:#30343c;--muted:#9ba1ab;--white:#f4f5f7;--silver:#d9dde3}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 50% -15%,#343942 0,#111318 36%,var(--bg) 72%);color:var(--white);font:15px Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}button,input{font:inherit}button{cursor:pointer}main{max-width:760px;margin:auto;padding:calc(16px + env(safe-area-inset-top)) 15px calc(92px + env(safe-area-inset-bottom))}
header{display:flex;justify-content:space-between;align-items:center;margin:5px 2px 20px}.brand{font-weight:950;letter-spacing:.23em;font-size:14px}.brand span{color:#8f96a1}.avatar{width:37px;height:37px;border:1px solid #555b65;border-radius:50%;display:grid;place-items:center;background:linear-gradient(145deg,#353a43,#111318);font-weight:800}
.hero{position:relative;overflow:hidden;padding:24px 21px;border:1px solid #444a54;border-radius:22px;background:linear-gradient(115deg,#272c34,#14171c 70%);box-shadow:0 18px 55px #0006;margin-bottom:22px}.hero:after{content:"✨";position:absolute;right:22px;top:15px;font-size:105px;color:#ffffff0b}.eyebrow{font-size:10px;letter-spacing:.22em;color:#aeb5bf;font-weight:800}.hero h1{font-size:35px;line-height:1.02;letter-spacing:-.055em;margin:12px 0}.hero p{max-width:290px;color:#b1b7c0;font-size:12px;line-height:1.6;margin:0 0 17px}.primary{border:0;border-radius:12px;padding:13px 17px;background:linear-gradient(120deg,#f3f4f5,#b9c0ca);color:#111318;font-weight:850;font-size:12px;box-shadow:0 6px 20px #0004}
.sectionhead{display:flex;justify-content:space-between;align-items:end;margin:22px 2px 12px}.sectionhead h2{font-size:18px;margin:0;letter-spacing:-.03em}.muted{color:var(--muted);font-size:11px}
.search{width:100%;border:1px solid var(--line);border-radius:13px;background:#111318;color:white;padding:13px 14px;outline:none;margin:0 0 12px}.search:focus,.field:focus{border-color:#9ca4af}
.chips{display:flex;gap:8px;overflow:auto;padding:0 0 13px;scrollbar-width:none}.chip{white-space:nowrap;border:1px solid #3a3f48;background:#15181d;color:#b8bec7;padding:8px 13px;border-radius:99px;font-size:11px}.chip.active{background:#dfe3e8;color:#101216;border-color:#dfe3e8;font-weight:800}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:11px}.product{overflow:hidden;border:1px solid #30343c;border-radius:17px;background:linear-gradient(145deg,#1d2026,#111317);min-width:0}.cover{height:142px;position:relative;display:grid;place-items:center;background:radial-gradient(circle at 50% 35%,#555d68,#252a32 45%,#15181d);font-size:46px;color:#e8ebef}.cover img{width:100%;height:100%;object-fit:contain}.cover .gift-live{width:100%;height:100%;object-fit:contain;display:block}.stocktag{position:absolute;left:9px;top:9px;padding:5px 8px;border-radius:99px;background:#080a0dcc;border:1px solid #555c66;font-size:9px;color:#e2e5e9}.productbody{padding:12px}.product h3{font-size:13px;margin:0 0 5px}.desc{font-size:10px;line-height:1.45;color:#9da4ae;min-height:28px}.price{display:flex;justify-content:space-between;align-items:center;margin:12px 0 9px;font-size:12px}.price b{font-size:14px;color:#f1f3f5}.smallbtn{width:100%;border:1px solid #565d67;border-radius:10px;padding:10px;background:#dfe3e8;color:#111318;font-size:11px;font-weight:850}.smallbtn.dark{background:#22262d;color:#e8ebef;border-color:#414751}
.notice{border:1px solid #343943;border-radius:13px;padding:12px;color:#9fa6b0;font-size:10px;line-height:1.5;margin:16px 0}
.bottom{position:fixed;z-index:10;bottom:0;left:0;right:0;padding:9px 10px calc(9px + env(safe-area-inset-bottom));background:#0b0d11ed;border-top:1px solid #30343b;backdrop-filter:blur(16px)}.nav{max-width:760px;margin:auto;display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:5px}.nav button{background:transparent;border:0;color:#9299a3;padding:7px 2px;font-size:9px;display:grid;gap:4px;justify-items:center}.nav button b{font-size:18px;font-weight:500}.nav button.active{color:#f3f4f6}.nav button.active b{filter:drop-shadow(0 0 8px #fff8)}
.view{display:none}.view.active{display:block}
.panel{border:1px solid var(--line);border-radius:17px;background:linear-gradient(145deg,#1b1e24,#111318);padding:16px;margin:12px 0}.row{display:flex;justify-content:space-between;align-items:center;gap:10px}.listrow{padding:13px 0;border-bottom:1px solid #30343a}.listrow:last-child{border:0}.badge{font-size:9px;border:1px solid #555c66;color:#c6cbd2;border-radius:99px;padding:5px 8px}
.modalback{position:fixed;inset:0;background:#000b;z-index:20;display:none;align-items:end;justify-content:center}.modalback.show{display:flex}.modal{width:min(100%,600px);max-height:88dvh;overflow:auto;background:#171a20;border:1px solid #444a54;border-radius:22px 22px 0 0;padding:19px 16px calc(22px + env(safe-area-inset-bottom))}.modalcover{height:190px;border-radius:15px;overflow:hidden;background:#272c34;display:grid;place-items:center;font-size:58px;margin-bottom:15px}.modalcover img{width:100%;height:100%;object-fit:cover}
.field{display:block;width:100%;margin:7px 0 12px;padding:12px;background:#0c0e12;border:1px solid #3b414a;border-radius:10px;color:#fff}.label{font-size:10px;color:#adb4bd}.adminitem{border-top:1px solid #343941;padding:12px 0}.actions{display:flex;gap:8px;margin-top:8px}.actions button{flex:1}
#status{font-size:11px;color:#aeb5bf;margin:10px 2px;min-height:16px}

/* animated neon storefront */
body{background:radial-gradient(ellipse at 18% 0%,#30217b 0,transparent 32%),radial-gradient(ellipse at 88% 18%,#24145d 0,transparent 30%),#101326;overflow-x:hidden}
body:before{content:"";position:fixed;inset:0;pointer-events:none;z-index:-1;opacity:.5;background-image:radial-gradient(#fff 1px,transparent 1.5px),radial-gradient(#9c8bff 1px,transparent 1.5px);background-size:87px 87px,131px 131px;animation:starDrift 32s linear infinite}
@keyframes starDrift{to{background-position:97px 107px,179px 197px}}@keyframes glowPulse{0%,100%{box-shadow:0 0 18px #714dff28}50%{box-shadow:0 0 32px #9b64ff60}}@keyframes floatUp{0%,100%{transform:translateY(0)}50%{transform:translateY(-5px)}}@keyframes liveScroll{to{transform:translateX(-50%)}}
main{max-width:1180px;padding-top:18px}header{padding:10px 15px;border:1px solid #ffffff12;border-radius:17px;background:#171b30df;backdrop-filter:blur(16px);box-shadow:0 10px 30px #0004}
.brand{font-size:17px;letter-spacing:.13em;background:linear-gradient(90deg,#fff,#b7a4ff,#57dfff);background-clip:text;-webkit-background-clip:text;color:transparent}.avatar{background:linear-gradient(145deg,#8a5cff,#272c67);border-color:#b8a0ff;box-shadow:0 0 18px #8a5cff66}
.hero{background:linear-gradient(115deg,#251b82,#4c27bd 48%,#171c53);border:1px solid #8e76ff99;box-shadow:0 18px 55px #4726c955;animation:glowPulse 5s ease-in-out infinite}.hero:after{content:"⭐";font-size:160px;color:#ffffff22;right:28px;top:-10px;animation:floatUp 4s ease-in-out infinite}.hero h1{font-size:clamp(38px,6vw,66px);text-shadow:0 5px 25px #12094b88}.hero p{color:#e0d9ff;max-width:410px;font-size:13px}.primary{background:linear-gradient(110deg,#fff,#c9c4ff 60%,#9eeaff);box-shadow:0 6px 25px #b29aff66}
.promo-grid{display:grid;grid-template-columns:1.55fr 1fr;gap:12px;margin:0 0 20px}.promo-main,.promo-side{border:1px solid #8f7aff80;border-radius:17px;background:linear-gradient(120deg,#3020a5,#5b35d0 55%,#18245f);padding:17px;position:relative;overflow:hidden;min-height:88px;box-shadow:0 10px 35px #331b9c55}.promo-main{grid-row:span 2;display:flex;flex-direction:column;justify-content:center;min-height:174px}.promo-main:after,.promo-side:after{content:"✨";position:absolute;right:12px;top:-16px;font-size:88px;color:#ffffff25;animation:floatUp 4s ease-in-out infinite}.promo-main strong{font-size:clamp(23px,4vw,36px);line-height:1.05;max-width:75%}.promo-main span,.promo-side span{font-size:11px;color:#e3ddff;margin-top:5px}.promo-side{display:flex;flex-direction:column;justify-content:center}.promo-side b,.promo-side span{position:relative;z-index:1}.promo-side b{font-size:19px}
.livebar{display:flex;align-items:center;gap:9px;overflow:hidden;padding:7px 0 15px;margin-bottom:8px}.livepill{flex:0 0 auto;background:#242a49;border:1px solid #555e9b;border-radius:10px;padding:9px 12px;font-size:10px;color:#e9eaff}.livepill i{display:inline-block;width:7px;height:7px;background:#4ef0a0;border-radius:50%;margin-right:5px;box-shadow:0 0 10px #4ef0a0}.live-track{display:flex;gap:8px;width:max-content;animation:liveScroll 28s linear infinite}.livebar:hover .live-track{animation-play-state:paused}
.product{background:linear-gradient(150deg,#28234f,#171a31 70%);border:1px solid #6655b8;border-radius:17px;box-shadow:0 8px 25px #0004;transition:transform .22s,border-color .22s,box-shadow .22s}.product:hover{transform:translateY(-5px) scale(1.015);border-color:#b69cff;box-shadow:0 14px 32px #6c45ff44}.cover{background:radial-gradient(circle at 50% 35%,#7655db,#29245d 55%,#17182d);height:150px}.stocktag{background:#11152be8;border-color:#8171d7}.smallbtn{background:linear-gradient(110deg,#a68aff,#58cfff);border:0;color:#10132b;transition:filter .2s,transform .2s}.smallbtn:hover{filter:brightness(1.13);transform:translateY(-1px)}.smallbtn.dark,.chip{background:#282b50;border-color:#5b5795;color:#e6e3ff}.chip.active{background:linear-gradient(110deg,#b79aff,#62d9ff);color:#14152b}.panel{background:linear-gradient(145deg,#242647,#17192e);border-color:#484a7c}.bottom{background:#15182bef;border-color:#4b4778}.nav button.active{color:#a995ff}.notice{background:#1b1d38;border-color:#4d477e}.modal{background:linear-gradient(145deg,#252647,#141729);border-color:#7162b7}
@media(min-width:760px){.hero{min-height:260px;padding:38px}.hero p{font-size:14px}.grid{grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}.cover{height:185px}.bottom{left:50%;right:auto;transform:translateX(-50%);width:min(650px,calc(100% - 30px));border:1px solid #4b4778;border-radius:18px 18px 0 0}}
@media(max-width:620px){.promo-grid{grid-template-columns:1fr 1fr}.promo-main{grid-column:span 2;grid-row:auto;min-height:140px}.promo-side{min-height:80px}.livebar{margin-right:-15px}}


/* VECTOR 2.0 polish */
:root{--accent:#a88bff;--cyan:#68dcff}
html{scroll-behavior:smooth}body{min-height:100vh}
button:focus-visible,input:focus-visible{outline:2px solid var(--cyan);outline-offset:3px}
.hero{border-radius:26px;min-height:230px;display:flex;flex-direction:column;justify-content:center}
.hero:before{content:"";position:absolute;inset:auto -60px -110px auto;width:260px;height:260px;border-radius:50%;background:radial-gradient(circle,#71d8ff35,transparent 68%)}
.hero .eyebrow{color:#c4b5ff}.hero p{position:relative;z-index:1}
.promo-grid{margin-top:4px}.promo-main,.promo-side{border-radius:20px;box-shadow:0 12px 32px #0005}
.product{border-radius:20px;overflow:hidden}.productbody{padding:14px}.product h3{font-size:14px;line-height:1.35}.desc{min-height:34px}
.cover{height:clamp(135px,22vw,190px)}.smallbtn,.primary{min-height:42px}
.panel{border-radius:20px;box-shadow:0 10px 28px #05061655}
.bottom{padding-top:10px}.nav button{min-height:48px;font-size:10px}.nav button.active{color:#b9a2ff}
.nav button.active b{color:#70e1ff}
.empty-state{grid-column:1/-1;text-align:center;padding:30px 18px;border:1px dashed #5c5790;border-radius:18px;background:#1a1c35;color:#c7c4e7}
.sectionhead{margin-top:25px}.search{font-size:14px}
.badge{padding:5px 9px;border-radius:99px;background:#2c2854;color:#d9d2ff}
.modal{max-height:88vh;overflow:auto;border-radius:24px}
@media(max-width:620px){main{padding-left:13px;padding-right:13px}.hero{padding:23px 18px}.hero h1{font-size:37px}.promo-grid{gap:9px}.promo-main,.promo-side{border-radius:15px}.productbody{padding:11px}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation-duration:.01ms!important;animation-iteration-count:1!important;scroll-behavior:auto!important;transition:none!important}}

/* Winter holiday atmosphere */
.holiday-banner{position:relative;isolation:isolate;overflow:hidden;display:flex;align-items:center;justify-content:space-between;gap:10px;margin:0 1px 17px;padding:13px 15px;border:1px solid #49634f;border-radius:17px;background:radial-gradient(ellipse at 50% 0%,#254331 0,#17251e 62%,#111a16 100%);box-shadow:0 10px 28px #06150b66}
.holiday-banner:before,.holiday-banner:after{content:"⭐  ·  💎  ·  ✨";position:absolute;color:#e5f4e8;opacity:.5;font-size:10px;letter-spacing:7px;pointer-events:none;animation:holiday-glimmer 4s ease-in-out infinite}
.holiday-banner:before{top:5px;left:14px}.holiday-banner:after{right:12px;bottom:5px;animation-delay:1.7s}
.holiday-copy{position:relative;z-index:1}.holiday-title{font-size:13px;font-weight:900;letter-spacing:.04em;color:#f0fff2}.holiday-sub{display:block;margin-top:4px;font-size:10px;color:#b8d2bd}
.holiday-trees{position:relative;z-index:1;display:flex;align-items:end;gap:3px;font-size:27px;filter:drop-shadow(0 4px 5px #0006)}
.holiday-trees span:nth-child(2){font-size:35px}.holiday-trees span:nth-child(3){font-size:23px}
.hero{border-color:#526b58;background:linear-gradient(115deg,#263b30,#171e1b 70%)}.hero:after{content:"💎";color:#d8f1df12}
.holiday-sparkle{display:inline-block;margin-left:5px;color:#d7f0dc;animation:holiday-glimmer 3s ease-in-out infinite}
@keyframes holiday-glimmer{0%,100%{opacity:.35;transform:translateY(0)}50%{opacity:.9;transform:translateY(-2px)}}
@media(prefers-reduced-motion:reduce){.holiday-banner:before,.holiday-banner:after,.holiday-sparkle{animation:none}}

/* Subtle falling snow and festive lights */
.snow-layer{position:fixed;inset:0;z-index:20;overflow:hidden;pointer-events:none;contain:strict}
.snow-layer span{position:absolute;top:-35px;color:#e8f4ec;text-shadow:0 0 9px #c5f4d0aa;opacity:.62;animation:snow-fall linear infinite}
.snow-layer span:nth-child(1){left:7%;font-size:12px;animation-duration:13s}
.snow-layer span:nth-child(2){left:19%;font-size:8px;animation-duration:17s;animation-delay:-8s}
.snow-layer span:nth-child(3){left:34%;font-size:15px;animation-duration:19s;animation-delay:-4s}
.snow-layer span:nth-child(4){left:48%;font-size:9px;animation-duration:14s;animation-delay:-11s}
.snow-layer span:nth-child(5){left:63%;font-size:13px;animation-duration:18s;animation-delay:-6s}
.snow-layer span:nth-child(6){left:77%;font-size:8px;animation-duration:16s;animation-delay:-2s}
.snow-layer span:nth-child(7){left:89%;font-size:14px;animation-duration:20s;animation-delay:-13s}
.snow-layer span:nth-child(8){left:96%;font-size:9px;animation-duration:15s;animation-delay:-9s}
@keyframes snow-fall{0%{transform:translate3d(0,-5vh,0) rotate(0);opacity:0}12%{opacity:.62}50%{transform:translate3d(18px,52vh,0) rotate(150deg)}88%{opacity:.5}100%{transform:translate3d(-12px,110vh,0) rotate(320deg);opacity:0}}
.holiday-garland{height:8px;margin:-4px 3px 15px;border-radius:0 0 50% 50%;background:radial-gradient(circle at 5% 50%,#f1d58a 0 3px,transparent 4px),radial-gradient(circle at 18% 50%,#c9e6ce 0 3px,transparent 4px),radial-gradient(circle at 31% 50%,#f1d58a 0 3px,transparent 4px),radial-gradient(circle at 44% 50%,#c9e6ce 0 3px,transparent 4px),radial-gradient(circle at 57% 50%,#f1d58a 0 3px,transparent 4px),radial-gradient(circle at 70% 50%,#c9e6ce 0 3px,transparent 4px),radial-gradient(circle at 83% 50%,#f1d58a 0 3px,transparent 4px),radial-gradient(circle at 96% 50%,#c9e6ce 0 3px,transparent 4px);filter:drop-shadow(0 0 5px #b5d7bd55)}
.hero .eyebrow:before{content:"💎  ";color:#d8eadb}
@media(prefers-reduced-motion:reduce){.snow-layer{display:none}.holiday-garland{filter:none}}

/* Daily case roulette */
.case-roulette{position:relative;margin:22px 0 16px;padding:15px 0;border:1px solid #6254a5;border-radius:18px;background:radial-gradient(ellipse at 50% 45%,#37306b 0%,#17172e 62%,#111322 100%);overflow:hidden;box-shadow:inset 0 0 32px #8b65ff18,0 12px 30px #0005}
.case-roulette:before,.case-roulette:after{content:"";position:absolute;top:0;bottom:0;width:42px;z-index:2;pointer-events:none}.case-roulette:before{left:0;background:linear-gradient(90deg,#15162a,transparent)}.case-roulette:after{right:0;background:linear-gradient(270deg,#15162a,transparent)}
.roulette-pointer{position:absolute;z-index:3;left:50%;top:5px;bottom:5px;width:3px;transform:translateX(-50%);border-radius:4px;background:#ffe08a;box-shadow:0 0 9px #ffcf58,0 0 20px #ffcf58aa}
.roulette-track{display:flex;gap:10px;width:max-content;padding:8px 18px;transform:translateX(0);will-change:transform}
.roulette-card{width:104px;height:112px;flex:0 0 104px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:8px;border:1px solid #555080;border-radius:13px;background:linear-gradient(160deg,#29254e,#17182c);color:#f4efff;box-shadow:0 5px 14px #0004;transition:border-color .2s,box-shadow .2s}
.roulette-card .roulette-icon{font-size:32px;line-height:1}.roulette-card .roulette-label{font-size:11px;font-weight:800;text-align:center;padding:0 5px}.roulette-card.winner{border-color:#ffe08a;background:linear-gradient(160deg,#59452d,#292044);box-shadow:0 0 25px #ffc85d88,inset 0 0 18px #ffdf7540;transform:scale(1.04)}
.case-caption{text-align:center;color:#b9b3d6;font-size:12px;min-height:18px;margin:8px 0 14px}.case-result-win{border-color:#8e78df!important;color:#fff!important;background:linear-gradient(120deg,#302657,#1b203d)!important}
@media(prefers-reduced-motion:reduce){.roulette-track{transition:none!important}}

/* Full-width layout and reliable touch targets */
html,body{width:100%;max-width:100%;min-height:100%;overflow-x:hidden}
body{margin:0;touch-action:pan-y}
main{width:100%;max-width:none!important;margin:0;padding-left:clamp(12px,2.2vw,28px)!important;padding-right:clamp(12px,2.2vw,28px)!important;padding-bottom:calc(104px + env(safe-area-inset-bottom))!important}
header,.holiday-garland,.holiday-banner,.hero,.promo-grid,.livebar,.view{width:100%;max-width:none}
.bottom{position:fixed!important;z-index:1000!important;left:0!important;right:0!important;bottom:0!important;width:100%!important;max-width:none!important;transform:none!important;border-radius:0!important;padding-left:max(10px,env(safe-area-inset-left));padding-right:max(10px,env(safe-area-inset-right));pointer-events:auto!important}
.nav{width:100%;max-width:none!important;grid-template-columns:repeat(5,minmax(0,1fr));gap:4px}
.nav button{width:100%;min-width:0;min-height:52px;position:relative;z-index:2;pointer-events:auto;touch-action:manipulation}
button,a,input,textarea{pointer-events:auto;touch-action:manipulation}
button:disabled{opacity:.55;cursor:wait}
.snow-layer,.holiday-garland{pointer-events:none!important}
.view.active{position:relative;z-index:1}
.modalback{z-index:1100!important}
.case-roulette{width:100%;touch-action:pan-y}
@media(min-width:760px){.bottom{left:0!important;right:0!important;width:100%!important;max-width:none!important;border-radius:0!important}.nav{max-width:none!important}}
@media(max-width:620px){main{padding-left:12px!important;padding-right:12px!important}.grid{grid-template-columns:repeat(2,minmax(0,1fr))}}

.adminstats{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:9px;margin:12px 0}.adminstat{background:linear-gradient(145deg,#222039,#151522);border:1px solid rgba(164,139,255,.22);border-radius:14px;padding:13px}.adminstat b{display:block;font-size:23px;color:#d9ccff}.adminstat span{font-size:10px;color:#a8a2bc}.adminitem img{max-width:100%;border-radius:12px;display:block;margin:8px 0}.adminitem{overflow:hidden}
/* VECTOR shop visual refresh */
:root{--vector-violet:#9b7bff;--vector-cyan:#70e7ef;--vector-glow:rgba(143,111,255,.22)}
body{background:radial-gradient(ellipse at 12% 0%,rgba(108,79,210,.16),transparent 36%),radial-gradient(ellipse at 92% 18%,rgba(59,188,207,.09),transparent 30%),#0c0d19}
.hero{border:1px solid rgba(164,139,255,.26)!important;box-shadow:0 16px 48px rgba(0,0,0,.24),0 0 35px var(--vector-glow)!important}
.sectionhead{gap:10px}
.sectionhead h2{letter-spacing:-.035em}
.product{overflow:hidden;border:1px solid rgba(159,137,255,.19)!important;border-radius:20px!important;background:linear-gradient(155deg,rgba(39,35,67,.96),rgba(20,21,39,.98))!important;box-shadow:0 9px 28px rgba(0,0,0,.2);transition:transform .22s ease,border-color .22s ease,box-shadow .22s ease}
.product:active{transform:scale(.985)}
@media(hover:hover){.product:hover{transform:translateY(-4px);border-color:rgba(155,123,255,.62)!important;box-shadow:0 14px 34px rgba(0,0,0,.28),0 0 24px rgba(143,111,255,.13)}}
.product .cover{position:relative;overflow:hidden;background:radial-gradient(circle at 50% 35%,rgba(129,105,227,.24),rgba(22,22,42,.96))}
.product .cover img{transition:transform .35s ease}
@media(hover:hover){.product:hover .cover img{transform:scale(1.045)}}
.productbody{padding:13px!important}
.productbody h3{letter-spacing:-.02em}
.product .price{padding-top:10px;border-top:1px solid rgba(255,255,255,.07)}
.chip{border:1px solid rgba(160,139,255,.25)!important;background:rgba(34,31,57,.8)!important}
.chip.active{border-color:var(--vector-violet)!important;background:linear-gradient(120deg,rgba(124,91,224,.34),rgba(62,157,175,.18))!important;box-shadow:0 0 16px rgba(143,111,255,.15)}
.search,.field{border:1px solid rgba(160,139,255,.25)!important;background:rgba(22,23,42,.88)!important}
.primary,.smallbtn{background:linear-gradient(105deg,#7858dc,#4c9eae)!important;box-shadow:0 7px 20px rgba(103,83,205,.2);transition:filter .2s ease,transform .2s ease}
.primary:active,.smallbtn:active{transform:scale(.98)}
.sticker-teaser{position:relative;overflow:hidden;margin:0 0 16px;padding:20px;border:1px solid rgba(157,129,255,.38);border-radius:22px;background:radial-gradient(circle at 85% 12%,rgba(102,223,230,.16),transparent 34%),linear-gradient(135deg,#29224b,#171a31 72%);box-shadow:0 14px 35px rgba(0,0,0,.22)}
.sticker-teaser:after{content:"";position:absolute;width:130px;height:130px;right:-42px;bottom:-62px;border:1px solid rgba(173,151,255,.22);border-radius:50%;box-shadow:0 0 0 15px rgba(173,151,255,.035),0 0 0 31px rgba(173,151,255,.025)}
.sticker-teaser-icon{float:right;font-size:43px;filter:drop-shadow(0 0 13px rgba(255,211,125,.3))}
.sticker-teaser h3{margin:8px 0;font-size:20px;letter-spacing:-.03em}
.sticker-teaser p{max-width:290px;margin:0 0 14px;color:#c0bdd8;font-size:13px;line-height:1.55}
.sticker-soon{display:inline-flex;padding:7px 11px;border:1px solid rgba(160,139,255,.3);border-radius:999px;background:rgba(120,88,220,.16);color:#e2d9ff;font-size:10px;font-weight:800;letter-spacing:.08em}
@media(prefers-reduced-motion:reduce){.product,.product .cover img,.primary,.smallbtn{transition:none!important}}

/* VECTOR GIFTS 2.0 — restrained, Telegram-native storefront */
:root{color-scheme:dark;--bg:#0b0d12;--panel:#141821;--panel2:#1b2230;--line:#293243;--muted:#929caf;--white:#f4f6fb;--accent:#8ea8ff;--cyan:#78d5e8}
html,body{background:var(--bg)!important;color:var(--white)!important;font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif!important}
body:before,.snow-layer,.holiday-garland,.holiday-banner,.promo-grid,.livebar{display:none!important}
main{max-width:820px!important;margin:0 auto!important;padding:calc(12px + env(safe-area-inset-top)) 16px calc(100px + env(safe-area-inset-bottom))!important}
header{margin:0 0 18px!important;padding:9px 2px!important;border:0!important;border-radius:0!important;background:transparent!important;box-shadow:none!important}
.brand{font-size:15px!important;letter-spacing:.16em!important;background:none!important;color:#f5f7fb!important;-webkit-text-fill-color:initial!important}
.brand span{color:#8e9ab0!important}.avatar{background:#1b2433!important;border:1px solid #35435b!important;box-shadow:none!important;color:#dce7ff}
.hero{min-height:0!important;padding:25px 22px!important;border:1px solid #33425a!important;border-radius:22px!important;background:linear-gradient(125deg,#1b2638,#111722 72%)!important;box-shadow:none!important;animation:none!important;margin-bottom:22px!important}
.hero:after,.hero:before{display:none!important}.hero h1{font-size:clamp(34px,7vw,48px)!important;letter-spacing:-.045em!important;text-shadow:none!important;line-height:1.04!important}.hero p{color:#b4bfd0!important;font-size:13px!important;max-width:390px!important}.hero .eyebrow{color:#9db7ff!important}
.primary,.smallbtn{background:#dce6ff!important;color:#111827!important;border:0!important;border-radius:12px!important;box-shadow:none!important;font-weight:750!important;min-height:44px!important}
.smallbtn.dark{background:#202a3a!important;color:#e4ebf8!important;border:1px solid #35435a!important}
.sectionhead{margin:23px 1px 13px!important}.sectionhead h2{font-size:19px!important;letter-spacing:-.025em!important}
.panel,.product{background:#141a24!important;border:1px solid #293548!important;border-radius:17px!important;box-shadow:none!important}
.product{transition:border-color .15s ease!important}.product:hover{transform:none!important;border-color:#536887!important;box-shadow:none!important}
.cover{height:clamp(130px,24vw,190px)!important;background:#202a38!important}.cover img,.modalcover img{object-fit:cover!important}.stocktag{background:#111722!important;border:1px solid #3c4a60!important;color:#dce6f7!important}
.productbody{padding:13px!important}.product h3{font-size:14px!important}.desc{color:#9eabc0!important}.price{border-top:1px solid #293548!important}.price b{color:#e8efff!important}
.search,.field{background:#111722!important;border:1px solid #303d51!important;border-radius:12px!important;color:#f5f7fb!important}.search:focus,.field:focus{border-color:#829bc8!important}
.chip{background:#182131!important;border:1px solid #34435b!important;color:#d0daea!important}.chip.active{background:#dce6ff!important;color:#101827!important;border-color:#dce6ff!important;box-shadow:none!important}
.bottom{background:#0d121bed!important;border-top:1px solid #293548!important;backdrop-filter:blur(18px)!important}.nav button{color:#8e9bb0!important;font-size:10px!important}.nav button.active{color:#e5edff!important}.nav button.active b{color:#a9c2ff!important;filter:none!important}
.notice{background:#111a27!important;border:1px solid #2e4058!important;color:#b5c2d5!important;border-radius:14px!important}.badge{background:#1b2b3c!important;border-color:#3a506b!important;color:#d6e5ff!important}
.modalback{background:#000b!important}.modal{background:#131a25!important;border:1px solid #35445a!important;border-radius:22px 22px 0 0!important}
.case-roulette{background:#121c2a!important;border-color:#3b4e69!important;box-shadow:none!important}.roulette-card{background:#1b2637!important;border-color:#3b4e69!important}.roulette-card.winner{background:#263b50!important;border-color:#b9d3ff!important;box-shadow:0 0 0 1px #b9d3ff55!important;transform:none!important}.roulette-pointer{background:#b9d3ff!important;box-shadow:none!important}
.adminstat{background:#141c29!important;border-color:#2d3d53!important}.adminstat b{color:#dbe7ff!important}.adminstat span{color:#9eabc0!important}
#status{color:#9eabc0!important}
@media(min-width:760px){.grid{grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:14px!important}}
@media(max-width:620px){main{padding-left:14px!important;padding-right:14px!important}.hero{padding:22px 18px!important}.grid{grid-template-columns:repeat(2,minmax(0,1fr))!important}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}
#status{padding:9px 11px;margin:0 0 14px;border:1px solid #263448;border-radius:11px;background:#111722;font-size:11px}
.home-shortcuts{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:16px 0}
.shortcut{display:flex;flex-direction:column;gap:6px;min-height:94px;padding:14px;text-align:left;border:1px solid #2e4058;border-radius:16px;background:#141d2a;color:#f1f5fc}
.shortcut b{font-size:14px}.shortcut span{font-size:11px;color:#9eabc0;line-height:1.4}
.support-panel{padding:22px;border:1px solid #34445c;border-radius:20px;background:linear-gradient(145deg,#182536,#111722)}
.support-panel h2{margin:8px 0 10px;font-size:25px;letter-spacing:-.03em}
.support-panel p{color:#aab7ca;font-size:13px;line-height:1.65}
@media(max-width:380px){.home-shortcuts{gap:7px}.shortcut{padding:11px}}

/* VECTOR editorial storefront refresh */
:root{--bg:#090e18;--panel:#111a29;--panel2:#172337;--line:#26364b;--muted:#91a1b7;--white:#f2f6fc;--silver:#d9e4f2;--accent:#a9c7ff;--cyan:#7ddcff}
html{background:#090e18}
body{background:radial-gradient(ellipse at 50% -18%,#203653 0,transparent 46%),#090e18;color:#f2f6fc}
body:before,.snow-layer,.holiday-garland,.holiday-banner,.promo-grid,.livebar{display:none!important}
main{max-width:980px;padding-top:16px}
header{margin-bottom:18px;border:1px solid #293a50;border-radius:18px;background:#0e1725eF;box-shadow:0 12px 34px #0005}
.brand{background:none;color:#edf4ff;-webkit-text-fill-color:#edf4ff;letter-spacing:.18em}
.brand span{color:#8da5c4}
.avatar{background:linear-gradient(145deg,#29415f,#111c2c);border:1px solid #526b8b;box-shadow:none}
.hero{min-height:250px;padding:clamp(24px,5vw,42px);border:1px solid #405a79;border-radius:24px;background:linear-gradient(115deg,#1b304a,#101a29 75%);box-shadow:0 20px 55px #0006;animation:none}
.hero:after{content:"✨";color:#c8ddff16;animation:none}
.hero:before{background:radial-gradient(circle,#78cfff20,transparent 68%)}
.hero h1{font-size:clamp(38px,6vw,62px);text-shadow:none;letter-spacing:-.06em}
.hero .eyebrow{color:#a9c7e9}
.hero p{color:#b4c4d8}
.primary{background:#dce9f8;color:#101a29;box-shadow:none;border-radius:12px}
.primary:hover,.smallbtn:hover{filter:brightness(1.06);transform:translateY(-1px)}
.sectionhead h2{font-size:20px;letter-spacing:-.04em}
.grid{gap:14px}
.product{background:#101a29;border:1px solid #2a3b52;box-shadow:0 12px 30px #0003;transition:border-color .18s,transform .18s}
.product:hover{transform:translateY(-3px);border-color:#6e91ba;box-shadow:0 14px 32px #0005}
.cover{background:radial-gradient(circle at 50% 35%,#344b68,#172538 62%);height:clamp(145px,22vw,205px)}
.stocktag{background:#0b1421eF;border-color:#536b88;color:#dce9f8}
.productbody{padding:15px}
.product h3{font-size:14px;color:#f3f7fd}
.desc{color:#9eafc4}
.price b{color:#e6f0ff}
.smallbtn{background:#dce9f8;color:#101a29;border:0;border-radius:11px}
.smallbtn.dark{background:#1b2a3d;color:#dce9f8;border:1px solid #344b67}
.chip{background:#142238;border-color:#344b67;color:#c5d5e8}
.chip.active{background:#dce9f8;color:#101a29;border-color:#dce9f8}
.search,.field{background:#0d1725;border-color:#2d4058;color:#f2f6fc}
.search:focus,.field:focus{border-color:#8eb8e8;box-shadow:0 0 0 3px #8eb8e81a}
.panel{background:#111c2b;border-color:#2a3d55;box-shadow:0 12px 30px #0003}
.notice{background:#101c2b;border-color:#2b415d;color:#b1c2d7}
.badge{background:#1b2d43;border-color:#405b7a;color:#d5e6fb}
.bottom{background:#0b1422ed;border-color:#263a53}
.nav button{color:#8296b1}
.nav button.active,.nav button.active b{color:#d8e8ff}
.modal{background:#111c2b;border-color:#344b67}
.support-panel{background:linear-gradient(145deg,#172b42,#101a29);border-color:#344b67}
.case-roulette{background:#101c2b!important;border-color:#344b67!important}
.roulette-card{background:#1a2a3e!important;border-color:#405a78!important}
.roulette-card.winner{background:#29415e!important;border-color:#c5ddff!important}
.roulette-pointer{background:#c5ddff!important}
#status{background:#101c2b;border-color:#2a405b;color:#b1c2d7}
@media(min-width:760px){.grid{grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}.cover{height:205px}}
@media(max-width:620px){main{padding-left:14px;padding-right:14px}.hero{min-height:220px;padding:24px 19px}.hero h1{font-size:39px}.grid{grid-template-columns:repeat(2,minmax(0,1fr))}.productbody{padding:12px}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important}}
/* Mobile navigation: keep exactly five tabs on one row */
.bottom{z-index:30;padding:7px 8px calc(7px + env(safe-area-inset-bottom))}.nav{display:grid!important;grid-template-columns:repeat(5,minmax(0,1fr))!important;gap:2px!important;width:100%;max-width:760px}.nav button{min-width:0!important;width:100%;min-height:48px;padding:5px 1px!important;font-size:9px!important;white-space:nowrap;overflow:hidden}.nav button b{font-size:17px!important}.nav button span{font-size:8px}main{padding-bottom:calc(100px + env(safe-area-inset-bottom))}
.premium-wrap{margin:18px 0}.premium-card{padding:20px;border-radius:20px;border:1px solid #536b8b;background:radial-gradient(circle at 100% 0,#29466a 0,transparent 48%),linear-gradient(145deg,#182b42,#101a29);box-shadow:0 16px 40px #0003}.premium-top,.premium-plans,.theme-actions{display:flex;gap:9px;flex-wrap:wrap}.premium-tag{font-size:10px;font-weight:900;letter-spacing:.14em;padding:7px 10px;border-radius:999px;background:#d9e8ff;color:#15243a}.premium-tag.plus{background:#e8e9ed;color:#262b34}.premium-card h2{margin:16px 0 8px}.premium-plans{margin-top:16px}.premium-plan{flex:1;min-width:125px;padding:13px;border:1px solid #526782;border-radius:14px;background:#101b2a;display:flex;flex-direction:column;gap:8px}.premium-plan span,.premium-note{font-size:12px;color:#aabbd0}.premium-plan button{margin-top:auto}.premium-note{margin-top:14px}.theme-actions{margin-top:10px}body.premium-blue .hero{background:linear-gradient(120deg,#1d4167,#14273f)!important}body.premium-silver .hero{background:linear-gradient(120deg,#46566b,#202c3b)!important}body.premium-silver .primary{background:#d9e0e9!important;color:#182333!important}body.premium-blue .primary{background:#b8d7ff!important;color:#10243a!important}
/* VECTOR full-screen premium refresh */
html,body{width:100%;min-height:100%;margin:0}
body{min-height:100dvh;background:radial-gradient(ellipse at 50% -10%,#203d5d 0,#0c1726 43%,#07101b 100%);overflow-x:hidden}
main{width:100%;max-width:none;min-height:100dvh;margin:0;padding:calc(16px + env(safe-area-inset-top)) clamp(15px,3vw,34px) calc(108px + env(safe-area-inset-bottom))}
header{max-width:1180px;margin:5px auto 22px}
.hero,.promo-grid,.livebar,#homeView,#catalogView,#cartView,#profileView,#caseView,#supportView,#adminView{max-width:1180px;margin-left:auto;margin-right:auto}
.hero{border:1px solid #385575;background:radial-gradient(circle at 88% 18%,#3b6b9950,transparent 34%),linear-gradient(125deg,#1d3855,#101d2e 75%);box-shadow:0 24px 70px #0007}
.hero h1{max-width:650px;font-size:clamp(36px,6vw,58px);line-height:1.02}.hero p{max-width:490px;font-size:14px}
.bottom{left:0!important;right:0!important;bottom:0!important;transform:none!important;width:100%!important;max-width:none!important;border-radius:20px 20px 0 0!important;background:#091321f2!important;border:1px solid #29415d!important;border-bottom:0!important;padding:8px 10px calc(8px + env(safe-area-inset-bottom))!important}
.nav{max-width:900px!important;grid-template-columns:repeat(5,minmax(0,1fr))!important;gap:4px!important}.nav button{min-width:0!important;min-height:54px!important;color:#91a7c0!important;font-size:10px!important}.nav button b{font-size:20px!important}.nav button.active,.nav button.active b{color:#d8eaff!important}
.grid{gap:14px}.product{border:1px solid #304963!important;border-radius:20px!important;background:linear-gradient(155deg,#17283c,#0e1928)!important;box-shadow:0 15px 34px #0004;overflow:hidden}
.cover{height:clamp(150px,24vw,245px)!important;background:radial-gradient(circle at 50% 40%,#42678c,#1a2e45 62%,#122033)!important;display:grid;place-items:center;position:relative}.cover>img{width:100%;height:100%;object-fit:cover}
.gift-art{width:100%;height:100%;display:grid;place-items:center;position:relative;overflow:hidden;background:radial-gradient(circle at 50% 40%,#527aa055,transparent 45%),linear-gradient(145deg,#213c59,#101d2e)}
.gift-art:before,.gift-art:after{content:"";position:absolute;border:1px solid #b8d7ff30;border-radius:50%;width:180px;height:180px}.gift-art:after{width:240px;height:240px}.gift-art span{font-size:clamp(64px,9vw,100px);filter:drop-shadow(0 14px 18px #0008);position:relative;z-index:1}
.productbody{padding:15px!important}.product h3{font-size:15px!important;color:#edf5ff}.desc{color:#a7bad0!important}.price{margin:12px 0}.stocktag{background:#0b1725dc!important;border:1px solid #6482a5;color:#d9eaff!important}
.primary{background:linear-gradient(120deg,#e1efff,#a9c9ee)!important;color:#10243a!important;border-radius:13px!important}.smallbtn{background:#1b3551!important;border-color:#426487!important;color:#e0edfb!important;border-radius:12px!important}.sectionhead h2{color:#e7f2ff}
.profile-hero{position:relative;overflow:hidden;text-align:center;padding:30px 18px 24px;border:1px solid #49698c;border-radius:26px;background:radial-gradient(circle at 50% 0,#4776a566,transparent 52%),linear-gradient(145deg,#1c3855,#0e1b2b);box-shadow:0 22px 55px #0005}
.profile-orbit{position:absolute;right:22px;top:15px;font-size:68px;color:#c5e1ff20}.profile-avatar{width:86px;height:86px;border-radius:28px;margin:0 auto 13px;display:grid;place-items:center;font-size:34px;font-weight:900;color:#14263c;background:linear-gradient(145deg,#f0f6ff,#9dbce0);border:3px solid #d5e8ff;box-shadow:0 10px 30px #0006}.profile-avatar.has-photo{overflow:hidden;padding:0;background:#14263c}.profile-avatar img,.cart-profile-avatar img,.avatar img{display:block;width:100%;height:100%;object-fit:cover;border-radius:inherit}.cart-profile-avatar{overflow:hidden}
.profile-kicker{font-size:10px;letter-spacing:.24em;color:#a9c9ed;font-weight:900}.profile-hero h1{margin:8px 0 4px;font-size:27px}.profile-id{font-size:11px;color:#a3b8cf}.profile-level{display:inline-block;margin-top:13px;padding:7px 12px;border:1px solid #6584a5;border-radius:99px;background:#d7eaff14;color:#d8eaff;font-size:9px;letter-spacing:.12em;font-weight:800}
.profile-stats{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:14px 0}.profile-stat{display:grid;gap:5px;padding:16px;border:1px solid #304b68;border-radius:18px;background:linear-gradient(145deg,#192e45,#101b2a)}.profile-stat span{font-size:20px}.profile-stat small{color:#9db2c9}.profile-stat b{font-size:25px;color:#e6f2ff}.profile-ref{border-color:#3a5878;background:linear-gradient(145deg,#1b3149,#101c2a)}
.premium-card{border-color:#48698d!important;background:radial-gradient(circle at 100% 0,#3b659255 0,transparent 48%),linear-gradient(145deg,#1a3048,#101c2a)!important}
@media(min-width:900px){.grid{grid-template-columns:repeat(3,minmax(0,1fr))!important}.cover{height:240px!important}}
@media(max-width:620px){main{padding-left:14px!important;padding-right:14px!important}.hero{min-height:245px;padding:24px 19px}.hero h1{font-size:39px}.grid{grid-template-columns:repeat(2,minmax(0,1fr))!important;gap:10px}.productbody{padding:11px!important}.cover{height:145px!important}.profile-hero{padding:26px 15px 21px}.bottom{border-radius:16px 16px 0 0!important}}

/* VECTOR GIFTS — BLUE PREMIUM DESIGN SYSTEM */
:root{color-scheme:dark;--bg:#07111f;--panel:#101d2e;--panel2:#17283d;--line:#29415e;--muted:#91a7c2;--white:#f2f7ff;--accent:#8dbbff;--ice:#dcecff;--glow:rgba(78,150,255,.16)}
html,body{min-height:100%;width:100%;background:#07111f!important;color:var(--white)!important;font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif!important}
body{background:radial-gradient(ellipse at 50% -18%,#1d3d62 0,transparent 48%),radial-gradient(ellipse at 100% 42%,#102b49 0,transparent 32%),#07111f!important}
body:before,.snow-layer,.holiday-garland,.holiday-banner,.promo-grid,.livebar{display:none!important}
main{width:100%!important;max-width:1120px!important;margin:0 auto!important;padding:calc(14px + env(safe-area-inset-top)) clamp(14px,3vw,30px) calc(112px + env(safe-area-inset-bottom))!important}
header{margin:0 0 22px!important;padding:12px 0!important;border:0!important;border-bottom:1px solid #263d57!important;border-radius:0!important;background:transparent!important;box-shadow:none!important}
.brand{font-size:16px!important;letter-spacing:.2em!important;color:#f2f7ff!important;background:none!important;-webkit-text-fill-color:#f2f7ff!important}
.brand span{color:#8bbdff!important}
.avatar{width:43px!important;height:43px!important;border-radius:15px!important;background:linear-gradient(145deg,#2c5685,#14243a)!important;border:1px solid #5b86b5!important;box-shadow:0 7px 22px #0005!important}
.hero{position:relative;min-height:265px!important;padding:clamp(25px,5vw,46px)!important;margin:0 0 26px!important;border:1px solid #42648a!important;border-radius:28px!important;background:linear-gradient(120deg,#1c3d61 0%,#142a45 52%,#0d1b2e 100%)!important;box-shadow:0 24px 60px #0005,0 0 44px #3177bd18!important;animation:none!important}
.hero:before{content:"";position:absolute;right:-75px;bottom:-140px;width:340px;height:340px;border-radius:50%;background:radial-gradient(circle,#8ccaff2b,transparent 68%)!important}
.hero:after{content:"✨";display:block!important;position:absolute;right:clamp(18px,6vw,65px);top:25px;font-size:clamp(100px,17vw,190px)!important;color:#d9ecff19!important;animation:none!important}
.hero .eyebrow{position:relative;z-index:1;color:#a9d0ff!important;letter-spacing:.2em}
.hero h1{position:relative;z-index:1;max-width:650px;font-size:clamp(39px,7vw,68px)!important;line-height:.98!important;letter-spacing:-.065em!important;color:#f5f9ff;text-shadow:none!important}
.hero p{position:relative;z-index:1;max-width:420px!important;color:#c0d2e7!important;font-size:14px!important;line-height:1.65}
.primary,.smallbtn{min-height:45px!important;border:0!important;border-radius:13px!important;background:linear-gradient(115deg,#e5f1ff,#9fcaff)!important;color:#0b1a2c!important;font-weight:850!important;box-shadow:0 8px 22px #0003!important}
.smallbtn.dark{background:#1b3049!important;color:#e5f1ff!important;border:1px solid #3c5878!important;box-shadow:none!important}
.sectionhead{margin:27px 2px 14px!important}.sectionhead h2{font-size:21px!important;letter-spacing:-.04em!important}
.grid{grid-template-columns:repeat(2,minmax(0,1fr))!important;gap:14px!important}
.product{overflow:hidden!important;border:1px solid #2b4563!important;border-radius:21px!important;background:linear-gradient(155deg,#14253a,#0e1929)!important;box-shadow:0 12px 32px #0003!important;transition:transform .18s,border-color .18s!important}
.product:active{transform:scale(.985)!important}
.cover{height:clamp(145px,25vw,220px)!important;background:radial-gradient(circle at 50% 35%,#355b80,#172b43 65%,#102034)!important}
.cover img,.modalcover img{width:100%;height:100%;object-fit:cover!important}
.gift-art{width:100%;height:100%;display:grid;place-items:center;background:radial-gradient(circle at 50% 35%,#4777a4,#1a3552 60%,#102034)}
.gift-art span{font-size:clamp(55px,9vw,88px);filter:drop-shadow(0 12px 14px #0007)}
.stocktag{background:#0b1726eF!important;border:1px solid #476789!important;color:#dcecff!important}
.productbody{padding:15px!important}.product h3{font-size:15px!important;letter-spacing:-.025em!important;color:#f2f7ff}
.desc{min-height:32px;color:#9eb2ca!important;font-size:11px!important;line-height:1.5}
.price{border-top:1px solid #2a405a!important;padding-top:11px!important}.price b{color:#e6f2ff!important;font-size:15px!important}
.search,.field{background:#0c1929!important;border:1px solid #2d4663!important;border-radius:13px!important;color:#f4f8ff!important}
.search:focus,.field:focus{border-color:#8dbbff!important;box-shadow:0 0 0 3px #8dbbff20!important}
.chip{background:#12243a!important;border:1px solid #34516f!important;color:#c6d9ef!important}
.chip.active{background:#dcecff!important;border-color:#dcecff!important;color:#102039!important;box-shadow:none!important}
.panel{background:linear-gradient(145deg,#14253a,#0e1a2a)!important;border:1px solid #2c4562!important;border-radius:20px!important;box-shadow:0 14px 32px #0003!important}
.notice{background:#102137!important;border:1px solid #2e4a68!important;color:#b9cce2!important;border-radius:15px!important}
.badge{background:#1b3551!important;border:1px solid #42658a!important;color:#dcecff!important}
.bottom{position:fixed!important;z-index:1000!important;left:0!important;right:0!important;bottom:0!important;width:100%!important;padding:9px max(12px,env(safe-area-inset-left)) calc(9px + env(safe-area-inset-bottom)) max(12px,env(safe-area-inset-right))!important;background:#091522ed!important;border-top:1px solid #29415d!important;backdrop-filter:blur(22px)!important}
.nav{width:100%!important;max-width:760px!important;margin:0 auto!important;grid-template-columns:repeat(5,minmax(0,1fr))!important;gap:5px!important}
.nav button{min-width:0!important;min-height:55px!important;border-radius:14px!important;color:#8298b2!important;font-size:10px!important;gap:4px!important}
.nav button b{font-size:20px!important}
.nav button.active{background:#1a3049!important;color:#eff6ff!important}
.nav button.active b{color:#9bc9ff!important;filter:none!important}
.modalback{background:#020914c9!important;backdrop-filter:blur(7px)!important}
.modal{background:linear-gradient(155deg,#172b43,#0d1929)!important;border:1px solid #3b5b7c!important;border-radius:26px 26px 0 0!important;box-shadow:0 -20px 70px #0008!important}
.modalcover{background:radial-gradient(circle,#355a7e,#13263d)!important;border:1px solid #385878}
#status{background:#102137!important;border:1px solid #2e4a68!important;border-radius:12px!important;color:#b9cce2!important;padding:10px 12px!important}
.adminstat{background:#14263c!important;border:1px solid #304b69!important;border-radius:16px!important}
.adminstat b{color:#c8e1ff!important}
.adminitem{border-color:#2b425c!important}
.case-roulette{background:#102137!important;border:1px solid #3b5d80!important;box-shadow:none!important}
.roulette-card{background:#1a3049!important;border:1px solid #426184!important}
.roulette-card.winner{background:#294b6d!important;border-color:#c7e4ff!important;box-shadow:0 0 25px #8dcaff55!important}
.roulette-pointer{background:#d4eaff!important;box-shadow:0 0 12px #9dccff!important}
.support-panel{background:linear-gradient(145deg,#18334f,#102137)!important;border-color:#3a5b7c!important}
.listrow{border-color:#2a4059!important}
#profileView .panel:first-of-type{border:1px solid #52769b!important;background:radial-gradient(ellipse at 90% 0%,#2c5276 0,transparent 48%),linear-gradient(145deg,#1a3552,#101d30)!important}
#profileAvatar{width:82px!important;height:82px!important;display:grid;place-items:center;border-radius:25px!important;background:linear-gradient(145deg,#4c83b6,#1a3552)!important;border:2px solid #9bcaff!important;box-shadow:0 10px 28px #0005,0 0 24px #70baff25!important;font-size:32px!important}
@media(min-width:760px){.grid{grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:18px!important}.cover{height:210px!important}.hero{min-height:300px!important}}
@media(max-width:620px){main{padding-left:13px!important;padding-right:13px!important}.hero{min-height:240px!important;padding:25px 19px!important;border-radius:23px!important}.hero h1{font-size:41px!important}.grid{grid-template-columns:repeat(2,minmax(0,1fr))!important;gap:10px!important}.cover{height:clamp(132px,42vw,178px)!important}.productbody{padding:11px!important}.product h3{font-size:13px!important}.nav button{font-size:9px!important}.nav button b{font-size:19px!important}}
@media(max-width:360px){.grid{gap:8px!important}.productbody{padding:9px!important}.nav button{font-size:8px!important}}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important;scroll-behavior:auto!important}}

/* VECTOR ARENA — original portal-inspired storefront */
:root{--accent:#69d5ff;--arena-violet:#7c79ff}
body{background:radial-gradient(ellipse at 12% 7%,#173b70 0,transparent 34%),radial-gradient(ellipse at 92% 18%,#28205f 0,transparent 32%),linear-gradient(180deg,#071321,#080d1b 55%,#090d19)}
body:before{opacity:.22;background-image:radial-gradient(#d9f3ff 1px,transparent 1.5px),radial-gradient(#8e9dff 1px,transparent 1.5px);background-size:113px 113px,173px 173px}
main{max-width:1180px!important;padding-top:16px!important;padding-bottom:110px!important}
header{margin:4px 0 17px;padding:12px 17px;border:1px solid #6abfff35;border-radius:17px;background:linear-gradient(100deg,#101d32ed,#121a30e8);box-shadow:0 12px 32px #0005}
.brand{font-size:16px;letter-spacing:.18em;background:linear-gradient(90deg,#fff,#a9ddff 65%,#8d9aff);background-clip:text;-webkit-background-clip:text;color:transparent}
.avatar{background:linear-gradient(145deg,#2c78b4,#29316d);border:1px solid #8bd6ff88;box-shadow:0 0 18px #3dbdff35}
.holiday-banner,.holiday-garland,.snow-layer{display:none!important}
.hero{min-height:300px;padding:clamp(26px,5vw,54px);border:1px solid #65caff75;border-radius:27px;background:radial-gradient(ellipse at 82% 50%,#368de866 0,transparent 33%),linear-gradient(112deg,#123b70,#1b3971 44%,#171d50);box-shadow:0 22px 65px #020916a8;isolation:isolate}
.hero:after{content:"✨";right:5%;top:5%;font-size:clamp(130px,19vw,230px);color:#c6ecff25;text-shadow:0 0 55px #4ccaff55;transform:rotate(12deg)}
.hero:before{content:"";position:absolute;z-index:-1;right:9%;bottom:-95px;width:320px;height:320px;border:1px solid #a6e5ff45;border-radius:50%;box-shadow:0 0 0 24px #a6e5ff09,0 0 0 52px #a6e5ff07,0 0 80px #48c9ff24}
.hero .eyebrow{color:#9fe4ff;font-size:10px;letter-spacing:.24em}
.hero h1{max-width:690px;font-size:clamp(39px,6.6vw,76px);line-height:.98;letter-spacing:-.06em;text-shadow:0 8px 35px #06112d}
.hero p{max-width:430px;color:#d4e8ff;font-size:13px;line-height:1.65}
.primary{background:linear-gradient(105deg,#f1fbff,#a7dcff 56%,#9aabff);color:#09172a;border-radius:12px;box-shadow:0 8px 25px #49bfff42;font-size:12px}
#status{margin:14px 0 16px;padding:10px 13px;border:1px solid #3d8acb55;border-radius:12px;background:#10223bd9;color:#b9dcf9}
.promo-grid{grid-template-columns:1.45fr 1fr;gap:11px;margin:0 0 15px}
.promo-main,.promo-side{border:1px solid #5b9de477;border-radius:18px;background:linear-gradient(120deg,#193e80,#3443a1 58%,#17264e);box-shadow:0 12px 32px #020b1c88}
.promo-main{min-height:170px;padding:21px}
.promo-main strong{font-size:clamp(25px,3.8vw,40px);letter-spacing:-.04em}
.promo-main span,.promo-side span{color:#d1e6ff}
.promo-side{background:linear-gradient(120deg,#172e53,#172449 60%,#29245c);min-height:78px}
.promo-side b{font-size:17px;color:#f0f7ff}
.promo-main:after,.promo-side:after{color:#b8e7ff28}
.livebar{padding:7px 0 13px}
.livepill{background:#10233b;border-color:#376c9c;color:#cbe9ff}
.livepill i{background:#5ef0b0;box-shadow:0 0 10px #5ef0b0}
.home-shortcuts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:11px;margin:10px 0 20px}
.shortcut{min-height:94px;text-align:left;padding:16px;border:1px solid #365f8c;border-radius:17px;background:linear-gradient(145deg,#142b49,#121c31);color:#f3f8ff;display:flex;flex-direction:column;justify-content:center;gap:8px;transition:transform .2s,border-color .2s,box-shadow .2s}
.shortcut:hover{transform:translateY(-3px);border-color:#72caff;box-shadow:0 10px 25px #0005}
.shortcut b{font-size:14px}.shortcut span{font-size:11px;color:#aac7e3}
.sectionhead{margin:24px 2px 13px}.sectionhead h2{font-size:21px;color:#f1f7ff}
.muted{color:#a7bfd8}
.product{border:1px solid #345b83;background:linear-gradient(155deg,#172b48,#101a2d 76%);box-shadow:0 9px 24px #0005}
.product:hover{border-color:#6bcaff;box-shadow:0 15px 34px #1c8bce35}
.cover{background:radial-gradient(circle at 50% 34%,#3987c4,#203b69 53%,#121d33);height:clamp(150px,19vw,205px)}
.stocktag{border-color:#66b9ed88;background:#07172be8;color:#dff4ff}
.price b{color:#a7e6ff}
.smallbtn{background:linear-gradient(105deg,#e9f8ff,#91d5ff);color:#0a1a2c}
.smallbtn.dark,.chip{background:#172b49;border-color:#426b96;color:#d8edff}
.chip.active{background:linear-gradient(105deg,#c8efff,#91aaff);color:#09192c}
.notice{background:#101f34;border-color:#355a7f;color:#a9c5e0}
.panel{background:linear-gradient(145deg,#172b46,#101a2c);border-color:#345779}
.bottom{background:#081525ed;border-color:#31577b;box-shadow:0 -10px 30px #0004}
.nav button{color:#91abc6}.nav button.active{color:#a8e3ff}.nav button.active b{color:#64d2ff}
.profile-hero,.premium-card,.support-panel,.sticker-teaser{background:linear-gradient(140deg,#18375f,#171f43)!important;border-color:#467eae!important}
.modal{background:linear-gradient(145deg,#142a45,#101a2d);border-color:#477ba6}
.empty-state{border-color:#3b739f;background:#10213a;color:#c7e9ff}
.case-roulette{border-color:#4b8db9;background:radial-gradient(ellipse at 50% 45%,#234a79,#101c32 70%)}
.roulette-card{background:linear-gradient(160deg,#1d4167,#14243d);border-color:#3d719d}
@media(min-width:760px){.hero{min-height:320px}.grid{grid-template-columns:repeat(4,minmax(0,1fr));gap:15px}.promo-main{min-height:180px}}
@media(max-width:620px){main{padding-left:12px!important;padding-right:12px!important}.hero{min-height:260px;padding:25px 20px}.hero h1{font-size:clamp(37px,10vw,52px)}.promo-grid{grid-template-columns:1fr 1fr}.promo-main{grid-column:span 2;min-height:145px}.home-shortcuts{gap:8px}.shortcut{padding:13px;min-height:90px}.shortcut b{font-size:12px}.shortcut span{font-size:10px}}
@media(prefers-reduced-motion:reduce){.shortcut,.product{transition:none}}


/* VECTOR ARENA — final home-page polish */
.promo-grid{display:grid!important;grid-template-columns:1.45fr 1fr!important;gap:12px!important;margin:0 0 16px!important}
.promo-main,.promo-side{display:flex!important;position:relative;overflow:hidden;isolation:isolate;border-radius:20px!important;border:1px solid #6abfff66!important;background:linear-gradient(115deg,#154b82,#31499a 58%,#29245f)!important;box-shadow:0 14px 34px #0005!important}
.promo-main{grid-row:span 2;min-height:180px!important;padding:22px!important;flex-direction:column;justify-content:center;align-items:flex-start}
.promo-main:before{content:"";position:absolute;z-index:-1;right:-34px;bottom:-80px;width:230px;height:230px;border:1px solid #d5f1ff55;border-radius:50%;box-shadow:0 0 0 20px #d5f1ff0b,0 0 0 42px #d5f1ff09}
.promo-main:after{content:"⭐";position:absolute;right:18px;top:8px;font-size:100px;color:#d9f4ff35}
.promo-main strong{position:relative;z-index:1;max-width:75%;font-size:clamp(23px,3.8vw,38px)!important;line-height:1.04}
.promo-main span,.promo-side span{position:relative;z-index:1;color:#d9eaff!important;font-size:11px!important}
.promo-side{min-height:82px!important;padding:15px 18px!important;flex-direction:column;justify-content:center;background:linear-gradient(115deg,#1c3659,#252d65)!important}
.promo-side b{position:relative;z-index:1;font-size:17px!important;color:#f5f8ff!important}
.promo-side:after{content:"✨";position:absolute;right:12px;top:-12px;font-size:65px;color:#c5eaff25}
.livebar{display:flex!important;align-items:center!important;gap:9px!important;overflow:hidden!important;padding:8px 0 15px!important;margin:0 0 8px!important}
.livepill{flex:0 0 auto;background:#10233b!important;border:1px solid #416b93!important;border-radius:12px!important;color:#d9efff!important}
.live-track{display:flex!important;gap:8px!important;width:max-content!important;animation:liveScroll 32s linear infinite}
.home-shortcuts{display:grid!important;grid-template-columns:repeat(2,minmax(0,1fr))!important;gap:12px!important;margin:12px 0 24px!important}
.shortcut{min-height:106px!important;border:1px solid #41648a!important;border-radius:19px!important;background:linear-gradient(145deg,#172f4d,#101c30)!important;box-shadow:0 12px 26px #0004!important}
.shortcut:first-child{background:radial-gradient(circle at 90% 15%,#4c8edb44,transparent 45%),linear-gradient(145deg,#173e68,#111e35)!important}
.shortcut:nth-child(2){background:radial-gradient(circle at 90% 15%,#8375ff38,transparent 45%),linear-gradient(145deg,#252d5a,#111d34)!important}
.sectionhead{display:flex!important;align-items:center!important;justify-content:space-between!important;gap:10px!important}
.product{border-radius:20px!important}
.cover{position:relative!important;overflow:hidden!important}
.cover:after{content:"";position:absolute;inset:0;pointer-events:none;background:linear-gradient(180deg,transparent 58%,#07132130)}
.stocktag{z-index:2!important;top:10px!important;left:10px!important;border-radius:999px!important;padding:6px 9px!important;font-size:9px!important;letter-spacing:.04em}
.productbody .smallbtn{width:100%!important;min-height:40px!important}
.price{display:flex!important;align-items:center!important;justify-content:space-between!important;gap:8px!important}
.price .muted{font-size:9px!important;letter-spacing:.12em!important}
#cartView .panel{margin:12px 0!important;padding:16px!important}
#cartView .panel p{font-size:11px!important;line-height:1.5}
#giftForm .label{display:block!important;margin:12px 0 6px!important;color:#a9c5e0!important}
#giftForm .field{width:100%!important;margin-bottom:8px!important}
@media(max-width:620px){.promo-grid{grid-template-columns:1fr 1fr!important;gap:9px!important}.promo-main{grid-column:span 2;grid-row:auto;min-height:142px!important;padding:17px!important}.promo-main strong{font-size:25px!important}.promo-side{min-height:78px!important;padding:12px!important}.promo-side b{font-size:14px!important}.livebar{margin-right:-13px!important}.home-shortcuts{gap:9px!important}.shortcut{min-height:94px!important;padding:13px!important}}
@media(prefers-reduced-motion:reduce){.live-track{animation:none!important}}

/* VECTOR premium storefront redesign */
:root{--ice:#a7eaff;--blue:#398bff}
body{background:radial-gradient(ellipse at 12% 4%,#174b7a 0,transparent 34%),radial-gradient(ellipse at 92% 20%,#392c86 0,transparent 28%),linear-gradient(180deg,#07111f,#091426 55%,#060d18)!important}
body:before{opacity:.13!important}.snow-layer{display:none!important}
main{max-width:1240px!important;margin:0 auto!important;padding:20px clamp(14px,3vw,34px) 118px!important}
header{max-width:1240px;margin:0 auto 18px!important;padding:12px 17px!important;border-radius:16px!important;background:#0d1b2ddd!important;border:1px solid #284766!important}
.hero{min-height:290px!important;padding:clamp(25px,5vw,54px)!important;border-radius:28px!important;border:1px solid #4b9ad0!important;background:radial-gradient(circle at 82% 45%,#3db9ff33,transparent 24%),linear-gradient(115deg,#123b64,#102949 55%,#172052)!important;box-shadow:0 24px 70px #02091699!important;animation:none!important}
.hero:after{content:"✨"!important;right:7%!important;top:4%!important;font-size:clamp(130px,18vw,220px)!important;color:#bcecff22!important}
.hero h1{max-width:760px;font-size:clamp(42px,6.4vw,76px)!important;line-height:.98!important;letter-spacing:-.065em!important}
.hero p{max-width:500px!important;font-size:14px!important;color:#c5e1f4!important}.hero .eyebrow{color:#9fe5ff!important}
.primary{background:linear-gradient(105deg,#d9f6ff,#8acfff 55%,#a7a0ff)!important;color:#071729!important;box-shadow:0 9px 28px #51baff33!important;border-radius:13px!important}
#status{padding:9px 13px!important;border:1px solid #294765!important;border-radius:11px!important;background:#0d1d30!important;color:#a8c9e2!important}
.promo-grid{grid-template-columns:1.45fr 1fr!important;gap:14px!important;margin:18px 0!important}
.promo-main,.promo-side{border-radius:22px!important;border:1px solid #416da2!important;background:radial-gradient(circle at 90% 10%,#71cfff2b,transparent 35%),linear-gradient(130deg,#14558a,#253b83 62%,#31276e)!important;box-shadow:0 16px 38px #02091666!important}
.promo-main{min-height:190px!important;padding:25px!important}.promo-main strong{font-size:clamp(27px,3.8vw,43px)!important;max-width:78%!important}
.promo-side{min-height:88px!important;padding:20px!important;background:linear-gradient(125deg,#142c4a,#1b2c58)!important}.promo-side b{font-size:18px!important}
.livebar{display:none!important}.home-shortcuts{gap:14px!important;margin:20px 0 28px!important}
.shortcut{min-height:120px!important;padding:20px!important;border-radius:20px!important;border:1px solid #3b76a8!important;background:linear-gradient(135deg,#102d4b,#182b53)!important;text-align:left!important}
.shortcut b{font-size:17px!important;color:#eaf8ff!important}.shortcut span{font-size:12px!important;color:#a8cce5!important}
.sectionhead{margin:28px 2px 14px!important}.sectionhead h2{font-size:23px!important;letter-spacing:-.045em!important}
.product{border-radius:22px!important;border:1px solid #315779!important;background:linear-gradient(155deg,#142c48,#0d1b30)!important;box-shadow:0 13px 34px #02091480!important}
.product:hover{transform:translateY(-4px)!important;border-color:#76d7ff!important;box-shadow:0 18px 42px #087ec344!important}
.cover{height:clamp(170px,22vw,245px)!important;background:radial-gradient(circle at 50% 35%,#3175a7,#162c50 65%,#0d1a2c)!important}
.productbody{padding:16px!important}.product h3{font-size:16px!important}.desc{font-size:12px!important;line-height:1.55!important;color:#a9c5dc!important}
.price b{color:#a7eaff!important;font-size:16px!important}.stocktag{background:#071a2be8!important;border-color:#4c94c4!important;color:#c6efff!important}
.smallbtn{border-radius:12px!important;background:linear-gradient(105deg,#a8e9ff,#8bbaff)!important;color:#071729!important}
.panel{background:linear-gradient(145deg,#122945,#0b192c)!important;border-color:#294765!important}
.notice{background:#0d2035!important;border-color:#2d5778!important;color:#a9c8df!important}
.bottom{background:#081525ed!important;border-color:#284765!important;backdrop-filter:blur(22px)!important}
.nav button{color:#829bb2!important}.nav button.active{color:#b4edff!important;background:linear-gradient(180deg,#173b5b,#122b46)!important;border-radius:13px!important}.nav button.active b{color:#a6eaff!important}
.empty-state{min-height:230px!important;display:flex!important;flex-direction:column!important;align-items:center!important;justify-content:center!important;gap:10px!important;padding:28px!important;border:1px solid #315d80!important;border-radius:24px!important;background:radial-gradient(circle at 50% 0%,#1d4b6a,#10233b 65%)!important;color:#e4f6ff!important;text-align:center!important}
.empty-state .empty-symbol{display:grid;place-items:center;width:68px;height:68px;border:1px solid #5badd8;border-radius:22px;background:linear-gradient(145deg,#1d6590,#293b7b);font-size:30px;color:#c9f3ff;box-shadow:0 10px 35px #0e91cb44}
.empty-state strong{font-size:20px;color:#f1fbff}.empty-state p{max-width:360px;margin:0;color:#a9c9df;font-size:12px;line-height:1.6}.empty-state .empty-hint{font-size:10px;color:#80b3d2;letter-spacing:.08em;text-transform:uppercase}
@media(min-width:760px){.grid{grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:18px!important}.bottom{max-width:780px!important;left:50%!important;right:auto!important;transform:translateX(-50%)!important;border-radius:18px 18px 0 0!important;border:1px solid #284765!important}.nav{max-width:780px!important}}
@media(max-width:620px){.hero{min-height:250px!important;padding:24px 20px!important}.hero h1{font-size:42px!important}.promo-grid{grid-template-columns:1fr 1fr!important}.promo-main{grid-column:span 2;min-height:160px!important}.promo-side{min-height:90px!important}.grid{grid-template-columns:repeat(2,minmax(0,1fr))!important}.cover{height:150px!important}.productbody{padding:12px!important}.sectionhead h2{font-size:20px!important}}

/* VECTOR cart experience + Telegram sticker rendering */
.cart-hero{position:relative;overflow:hidden;padding:23px;margin:0 0 22px;border:1px solid #42648a;border-radius:25px;background:radial-gradient(circle at 90% 0,#4776a755,transparent 42%),linear-gradient(135deg,#1b3856,#101b2b);box-shadow:0 18px 42px #0005}.cart-hero-top{display:flex;justify-content:space-between;align-items:center}.cart-bag{font-size:38px;filter:drop-shadow(0 5px 12px #0007)}.cart-hero h2{font-size:29px;letter-spacing:-.05em;margin:13px 0 6px}.cart-hero>p{max-width:440px;color:#b5c8de;font-size:12px;line-height:1.6;margin:0 0 17px}.cart-profile{display:flex;align-items:center;gap:11px;padding:12px;border:1px solid #527293;border-radius:17px;background:#0a1726a8}.cart-profile-avatar{width:43px;height:43px;flex:0 0 43px;display:grid;place-items:center;border-radius:14px;background:linear-gradient(145deg,#8fc5ff,#315b87);color:#10233a;font-size:20px;font-weight:900}.cart-profile-copy{display:grid;gap:4px;min-width:0}.cart-profile-copy b{font-size:13px}.cart-profile-copy span{font-size:10px;color:#9eb4ce}.cart-balance{margin-left:auto;text-align:right;display:grid;gap:4px}.cart-balance small{font-size:8px;letter-spacing:.13em;color:#9eb4ce}.cart-balance b{font-size:15px;color:#e3f0ff;white-space:nowrap}.cart-items{display:grid;gap:10px}.cart-item{display:flex;align-items:center;gap:12px;padding:11px;border:1px solid #2d4865;border-radius:18px;background:linear-gradient(145deg,#15283d,#0e1928);min-width:0}.cart-item-art{width:78px;height:78px;flex:0 0 78px;overflow:hidden;display:grid;place-items:center;border-radius:14px;background:#1d3550}.cart-item-art img,.cart-item-art video,.cart-item-art .gift-live{width:100%;height:100%;object-fit:contain}.cart-item-art .gift-art{min-height:100%}.cart-item-info{display:grid;gap:5px;min-width:0;flex:1}.cart-item-info b{font-size:13px;overflow-wrap:anywhere}.cart-item-info span{font-size:10px;color:#c5d9ef}.cart-item-info small{font-size:9px;color:#91a7c2}.cart-remove{justify-self:start;padding:0;border:0;background:transparent;color:#9bbde4;font-size:10px;text-decoration:underline}.cart-item-price{align-self:flex-start;white-space:nowrap;font-size:12px;color:#e1efff}.cart-summary{margin-top:13px;padding:18px;border:1px solid #3c5a79;border-radius:20px;background:linear-gradient(145deg,#182f48,#101b2b);box-shadow:0 14px 32px #0003}.cart-summary .row b{font-size:22px;color:#e6f3ff}.cart-summary-note{margin:12px 0 15px;color:#9eb3cb;font-size:10px;line-height:1.55}.cart-submit{display:flex;justify-content:center;align-items:center;gap:10px}.cart-submit span{font-size:18px}.cart-continue{display:block;width:100%;margin-top:12px;padding:10px;border:0;background:transparent;color:#a9c5e4;font-size:11px}.cart-empty{padding:27px 18px;text-align:center;border:1px dashed #496887;border-radius:19px;background:#111f30}.cart-empty>span{display:block;font-size:43px;margin-bottom:10px}.cart-empty b{font-size:15px}.cart-empty p{max-width:270px;margin:8px auto 15px;color:#9eb2c9;font-size:11px;line-height:1.55}.gift-live{width:100%;height:100%;min-height:100px;display:grid;place-items:center;overflow:hidden}.gift-live svg{width:100%!important;height:100%!important;max-width:100%;max-height:100%}.gift-live-animated{background:radial-gradient(circle,#385d83,#14283e)}.gift-static{width:100%;height:100%;object-fit:contain!important}.sticker-fallback{font-size:54px;filter:drop-shadow(0 8px 12px #0008)}.sticker-load-failed{background:radial-gradient(circle,#385d83,#14283e)}
@media(max-width:420px){.cart-hero{padding:18px}.cart-item{gap:9px;padding:9px}.cart-item-art{width:66px;height:66px;flex-basis:66px}.cart-item-price{font-size:10px}.cart-profile{gap:8px}.cart-profile-avatar{width:38px;height:38px;flex-basis:38px}}

/* VECTOR blue crystal edition */
:root{--accent:#65bfff;--cyan:#83e8ff;--bg:#071426;--panel:#10243b;--panel2:#17314e;--line:#285078;--muted:#a8c1d9;--white:#f2f9ff}
body{background:radial-gradient(ellipse at 12% -8%,#1464a866 0,transparent 36%),radial-gradient(ellipse at 92% 20%,#174b8d70 0,transparent 34%),linear-gradient(160deg,#071426,#0a1830 55%,#07111f)!important}
body:before{background-image:radial-gradient(#9be8ff 1px,transparent 1.6px),radial-gradient(#fff 1px,transparent 1.7px);opacity:.28}
.hero{background:radial-gradient(circle at 90% 20%,#6fe5ff44,transparent 30%),linear-gradient(120deg,#0d4779,#1266a4 52%,#102b58)!important;border-color:#64caff99!important;box-shadow:0 20px 60px #006dbb44!important}
.hero:after{content:"💎";opacity:.8}.hero .eyebrow,.profile-kicker{color:#a7eaff}
.primary,.smallbtn{background:linear-gradient(110deg,#b8f1ff,#65bfff 55%,#4a8dff)!important;color:#07182c!important;box-shadow:0 8px 26px #2c9bdf55!important}
.product{background:linear-gradient(150deg,#153b60,#0d2038 72%)!important;border-color:#2b6898!important}
.cover{background:radial-gradient(circle at 50% 35%,#348fca,#17436d 55%,#0d2039)!important}
.panel{background:linear-gradient(145deg,#153554,#0c1d32)!important;border-color:#28577e!important}
.bottom{background:#07182bed!important;border-color:#24547a!important}
.nav button.active{color:#7ee4ff!important}.nav button.active b{color:#a9efff!important}
.cart-hero,.profile-hero{background:radial-gradient(circle at 85% 12%,#69dfff38,transparent 32%),linear-gradient(125deg,#0d4779,#153c70 52%,#101e43)!important;border-color:#58bce9!important}
.cart-bag,.profile-orbit{filter:drop-shadow(0 0 16px #68dfff88)}
.achievement-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin:12px 0}
.achievement-card{position:relative;overflow:hidden;min-height:112px;padding:14px;border:1px solid #3475a0;border-radius:17px;background:linear-gradient(145deg,#16466b,#102640);box-shadow:0 9px 24px #020b1880}
.achievement-card:after{content:"";position:absolute;width:90px;height:90px;right:-30px;top:-35px;border-radius:50%;background:#76dfff20}
.achievement-card span{display:block;font-size:25px;margin-bottom:8px}.achievement-card b{display:block;font-size:12px;color:#effaff}.achievement-card small{display:block;margin-top:5px;font-size:10px;color:#a8cce4;line-height:1.45}
.achievement-card.locked{opacity:.62;filter:saturate(.6)}.achievement-progress{height:5px;margin-top:10px;border-radius:99px;background:#071729;overflow:hidden;border:1px solid #6ab5d52b}.achievement-progress i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,#50bfff,#a9f0ff);box-shadow:0 0 10px #63d8ff88;transition:width .35s ease}
.task-list{display:grid;gap:9px;margin:0 0 22px}.task-card{display:flex;align-items:center;gap:12px;padding:13px;border:1px solid #315777;border-radius:17px;background:linear-gradient(120deg,#102943,#0c1928);box-shadow:0 8px 24px #0003}.task-card.task-done{border-color:#4b9eb0;background:linear-gradient(120deg,#123b46,#102637)}.task-icon{width:39px;height:39px;flex:0 0 39px;display:grid;place-items:center;border-radius:13px;background:#a4dfff18;font-size:21px}.task-copy{flex:1;min-width:0}.task-copy b{display:block;font-size:12px;color:#e8f7ff}.task-copy small{display:block;margin:4px 0 7px;font-size:10px;color:#a8cce4}.task-status{font-size:20px;color:#8ce5ff;font-weight:900}.leaderboard{padding:8px 15px!important}.leader-row{display:flex;align-items:center;gap:11px;padding:12px 0;border-bottom:1px solid #ffffff14}
.leader-row:last-child{border:0}.leader-rank{width:30px;height:30px;display:grid;place-items:center;border-radius:10px;background:#1d5480;color:#dff8ff;font-weight:900;font-size:12px}
.leader-name{flex:1;min-width:0;font-size:12px;font-weight:750}.leader-points{font-size:12px;color:#8ce5ff;font-weight:900}
@media(max-width:420px){.achievement-grid{gap:8px}.achievement-card{padding:12px;min-height:106px}}

/* VECTOR BLACK / CRIMSON — unified visual system */
:root{color-scheme:dark;--bg:#08090c;--panel:#14151a;--panel2:#1d1e24;--line:#39343a;--muted:#aaa3aa;--white:#f7f3f5;--accent:#ed233b;--cyan:#ff6677;--vector-red:#ed233b;--vector-deep:#760d20}
html,body{background:#08090c!important;color:#f7f3f5!important}
body{background:radial-gradient(ellipse at 50% -18%,#64101f66 0,transparent 38%),radial-gradient(ellipse at 100% 30%,#3a0c1744 0,transparent 32%),linear-gradient(180deg,#0b0a0d,#09090c 55%,#060609)!important}
body:before{background-image:radial-gradient(#ff344b 1px,transparent 1.7px),radial-gradient(#fff 1px,transparent 1.8px)!important;opacity:.10!important}
header{background:#111116eF!important;border:1px solid #3a252c!important;box-shadow:0 12px 32px #0008!important}
.brand{background:linear-gradient(90deg,#fff 0%,#ffb2bc 45%,#ed233b 100%)!important;background-clip:text!important;-webkit-background-clip:text!important;color:transparent!important}
.avatar{background:linear-gradient(145deg,#ed233b,#4c0b19)!important;border-color:#ff6577!important;box-shadow:0 0 20px #ed233b55!important}
.hero{background:radial-gradient(circle at 85% 30%,#ed233b38,transparent 29%),linear-gradient(120deg,#5b0d1b,#211016 58%,#111014)!important;border:1px solid #a72a40!important;box-shadow:0 22px 65px #000a,0 0 38px #d21b3530!important}
.hero:after{content:"✦"!important;color:#ff526b28!important;text-shadow:0 0 45px #ed233b55!important}
.hero .eyebrow,.profile-kicker{color:#ff8290!important}
.hero h1{color:#fff!important;text-shadow:0 5px 30px #000!important}
.hero p{color:#e0cbd0!important}
.primary,.smallbtn{background:linear-gradient(110deg,#ff5269,#d90f2e 58%,#8d1027)!important;color:#fff!important;border:1px solid #ff8290!important;box-shadow:0 8px 26px #e7193d44!important}
.primary:hover,.smallbtn:hover{filter:brightness(1.12)!important}
.promo-main,.promo-side{background:radial-gradient(circle at 90% 15%,#ff526b33,transparent 34%),linear-gradient(125deg,#5c1020,#2a1019 62%,#151116)!important;border:1px solid #9f3044!important;box-shadow:0 15px 38px #0008!important}
.promo-main:after,.promo-side:after{color:#ff8b9a2b!important}
.promo-main span,.promo-side span{color:#e9cbd1!important}
.promo-side b{color:#fff!important}
.livepill{background:#1b1015!important;border-color:#763044!important;color:#f5dce1!important}
.livepill i{background:#ff344f!important;box-shadow:0 0 10px #ff344f!important}
.sectionhead h2{color:#fff!important}
.muted{color:#aaa0a5!important}
.search,.field{background:#0d0d11!important;border-color:#413039!important;color:#fff!important}
.search:focus,.field:focus{border-color:#ed5268!important;box-shadow:0 0 0 3px #ed233b20!important}
.chip{background:#191419!important;border-color:#49313a!important;color:#d9cbd0!important}
.chip.active{background:linear-gradient(110deg,#ff536a,#c9102d)!important;color:#fff!important;border-color:#ff7c8e!important}
.product{background:linear-gradient(155deg,#24151b,#111014 76%)!important;border:1px solid #542633!important;box-shadow:0 12px 32px #0008!important}
.product:hover{border-color:#ef536a!important;box-shadow:0 16px 38px #d7193b30!important}
.cover{background:radial-gradient(circle at 50% 34%,#76263a,#32131f 55%,#100d12)!important}
.stocktag{background:#100b0fef!important;border-color:#a53a50!important;color:#ffe4e8!important}
.price b{color:#ff8293!important}
.panel{background:linear-gradient(145deg,#21151a,#111014)!important;border-color:#4b2933!important;box-shadow:0 12px 32px #0007!important}
.notice{background:#1a1116!important;border-color:#63303e!important;color:#d0b9c0!important}
.badge{background:#32141d!important;border-color:#8f3449!important;color:#ffc1ca!important}
.bottom{background:#0b090cf2!important;border-color:#51212e!important;box-shadow:0 -12px 35px #000b!important;backdrop-filter:blur(22px)!important}
.nav button{color:#91848a!important}
.nav button.active{color:#fff!important;background:linear-gradient(180deg,#47121f,#210e15)!important;border-radius:13px!important;box-shadow:inset 0 0 0 1px #8f3043!important}
.nav button.active b{color:#ff536b!important;filter:drop-shadow(0 0 9px #ed233b99)!important}
.modal{background:linear-gradient(145deg,#24151b,#100e12)!important;border-color:#743044!important}
.modalback{background:#000d!important}
.empty-state,.cart-empty{border-color:#713043!important;background:radial-gradient(circle at 50% 0,#481523,#171015 68%)!important;color:#f5e8eb!important}
.empty-state .empty-symbol{background:linear-gradient(145deg,#b51b37,#4b0d1c)!important;border-color:#ff6178!important;box-shadow:0 10px 35px #e7193d44!important}
.empty-state strong,.cart-empty b{color:#fff!important}
.empty-state p,.cart-empty p{color:#d0b2ba!important}
.cart-hero,.profile-hero,.premium-card,.support-panel,.sticker-teaser{background:radial-gradient(circle at 85% 10%,#ed233b35,transparent 34%),linear-gradient(125deg,#56101e,#241219 58%,#111014)!important;border-color:#8b3043!important}
.cart-profile{background:#100b0fbb!important;border-color:#713044!important}
.cart-profile-avatar{background:linear-gradient(145deg,#ff536b,#690d23)!important;color:#fff!important}
.cart-balance b,.cart-summary .row b{color:#ff8999!important}
.cart-item{background:linear-gradient(145deg,#24151b,#120f13)!important;border-color:#4c2934!important}
.cart-item-art{background:#32141e!important}
.cart-summary{background:linear-gradient(145deg,#29141c,#120f13)!important;border-color:#733044!important}
.cart-summary-note,.cart-profile-copy span{color:#c6aab2!important}
.cart-remove{color:#ff7c8e!important}
.profile-orbit,.cart-bag{filter:drop-shadow(0 0 16px #ed233b88)!important}
.achievement-card{background:linear-gradient(145deg,#391622,#171015)!important;border-color:#7c3042!important}
.achievement-card:after{background:#ff4d6820!important}
.achievement-card.locked{opacity:.62!important}
.achievement-progress{background:#100b0f!important;border-color:#8d3c4b55!important}
.achievement-progress i{background:linear-gradient(90deg,#b30f2d,#ff6479)!important;box-shadow:0 0 10px #ed233b88!important}
.task-card{background:linear-gradient(120deg,#28131b,#130f13)!important;border-color:#663042!important}
.task-card.task-done{background:linear-gradient(120deg,#3b111d,#1b1015)!important;border-color:#c63c54!important}
.task-icon{background:#ed233b20!important}
.task-status,.leader-points{color:#ff7589!important}
.leader-row{border-color:#ffffff12!important}
.leader-rank{background:linear-gradient(145deg,#a91632,#4a101d)!important;color:#fff!important}
.case-roulette{border-color:#8f3045!important;background:radial-gradient(ellipse at 50% 45%,#4a1828,#160e14 70%)!important;box-shadow:inset 0 0 32px #ed233b18,0 12px 30px #0008!important}
.case-roulette:before{background:linear-gradient(90deg,#160e14,transparent)!important}
.case-roulette:after{background:linear-gradient(270deg,#160e14,transparent)!important}
.roulette-pointer{background:#ff526b!important;box-shadow:0 0 9px #ff526b,0 0 20px #ff526baa!important}
.roulette-card{background:linear-gradient(160deg,#381622,#1a1116)!important;border-color:#713044!important;color:#fff!important}
.roulette-card.winner{border-color:#ff7386!important;background:linear-gradient(160deg,#71182d,#2d111b)!important;box-shadow:0 0 25px #ed233b88,inset 0 0 18px #ff647540!important}
.case-caption{color:#d4b8c0!important}
.adminstat{background:linear-gradient(145deg,#30151f,#171015)!important;border-color:#783044!important}
.adminstat b{color:#ff8192!important}
.adminitem{border-color:#512b36!important}
@media(min-width:760px){.hero{min-height:320px!important}.grid{grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:18px!important}}
@media(max-width:620px){.hero{min-height:250px!important}.promo-main,.promo-side{border-radius:18px!important}.product{border-radius:19px!important}}
@media(prefers-reduced-motion:reduce){body:before{animation:none!important}}

/* VECTOR — restrained editorial dark UI, no cartoon/neon treatment */
:root{--bg:#0b0c0f;--panel:#15171b;--panel2:#1c1e23;--line:#292c32;--muted:#9297a1;--white:#f1f2f4;--accent:#c9233b;--cyan:#e34b5e;--vector-red:#c9233b;--vector-deep:#741323}
html,body{background:#0b0c0f!important;color:#f1f2f4!important;font-family:Inter,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif!important}
body{background:#0b0c0f!important}
body:before{display:none!important;content:none!important}
header{background:#111317!important;border:1px solid #25282e!important;box-shadow:0 5px 18px #0005!important;backdrop-filter:blur(14px)!important}
.brand{background:none!important;color:#f4f4f5!important;-webkit-text-fill-color:#f4f4f5!important;letter-spacing:-.04em!important;font-weight:800!important}
.avatar{background:#271116!important;border:1px solid #71303d!important;box-shadow:none!important;color:#f2dce0!important}
.hero{background:#17191e!important;border:1px solid #30333a!important;border-left:3px solid #c9233b!important;box-shadow:0 8px 24px #0004!important}
.hero:after{display:none!important;content:none!important}
.hero .eyebrow,.profile-kicker{color:#d75b6c!important;letter-spacing:.12em!important}
.hero h1{color:#f5f5f6!important;text-shadow:none!important;letter-spacing:-.045em!important}
.hero p{color:#aeb2ba!important}
.primary,.smallbtn{background:#c9233b!important;color:#fff!important;border:1px solid #d9475b!important;box-shadow:none!important;border-radius:10px!important;font-weight:650!important}
.primary:hover,.smallbtn:hover{background:#a91c30!important;filter:none!important}
.promo-main,.promo-side{background:#17191e!important;border:1px solid #30333a!important;box-shadow:none!important}
.promo-main:after,.promo-side:after{display:none!important}
.promo-main span,.promo-side span{color:#aeb2ba!important}
.promo-side b{color:#f1f2f4!important}
.livepill{background:#17191e!important;border:1px solid #343840!important;color:#c6c9cf!important}
.livepill i{background:#c9233b!important;box-shadow:none!important}
.sectionhead h2{color:#f2f3f5!important;letter-spacing:-.025em!important}
.muted{color:#9297a1!important}
.search,.field{background:#101216!important;border:1px solid #30343b!important;color:#f1f2f4!important;border-radius:10px!important}
.search:focus,.field:focus{border-color:#b82b40!important;box-shadow:0 0 0 2px #c9233b20!important}
.chip{background:#17191e!important;border:1px solid #30343b!important;color:#b9bdc5!important;border-radius:9px!important}
.chip.active{background:#35151c!important;color:#f3dfe2!important;border-color:#873242!important}
.product{background:#15171b!important;border:1px solid #2d3037!important;box-shadow:0 5px 16px #0003!important;border-radius:14px!important}
.product:hover{border-color:#82404b!important;box-shadow:0 8px 22px #0005!important}
.cover{background:#1b1d22!important}
.stocktag{background:#101216!important;border:1px solid #383b42!important;color:#d6d8dd!important}
.price b{color:#e15a6c!important}
.panel{background:#15171b!important;border:1px solid #2d3037!important;box-shadow:none!important;border-radius:14px!important}
.notice{background:#191519!important;border:1px solid #4a2b32!important;color:#c8b7bb!important}
.badge{background:#32151c!important;border:1px solid #71303d!important;color:#e8b8c0!important}
.bottom{background:#101216f5!important;border-color:#292c32!important;box-shadow:0 -5px 18px #0006!important;backdrop-filter:blur(16px)!important}
.nav button{color:#858b95!important}
.nav button.active{color:#f5f5f6!important;background:#241419!important;border-radius:10px!important;box-shadow:inset 0 -2px #c9233b!important}
.nav button.active b{color:#e34b5e!important;filter:none!important}
.modal{background:#17191e!important;border:1px solid #383039!important;box-shadow:0 20px 70px #000b!important}
.modalback{background:#000c!important}
.empty-state,.cart-empty{border:1px solid #343039!important;background:#151419!important;color:#e6e6e8!important}
.empty-state .empty-symbol{background:#29151a!important;border:1px solid #73303e!important;box-shadow:none!important}
.empty-state strong,.cart-empty b{color:#f4f4f5!important}
.empty-state p,.cart-empty p{color:#a7a5aa!important}
.cart-hero,.profile-hero,.premium-card,.support-panel,.sticker-teaser{background:#17191e!important;border:1px solid #353039!important;border-left:2px solid #bd263b!important}
.cart-profile{background:#111317!important;border:1px solid #30333a!important}
.cart-profile-avatar{background:#32151d!important;color:#f4e7e9!important}
.cart-balance b,.cart-summary .row b{color:#e15a6c!important}
.cart-item{background:#17191e!important;border:1px solid #30333a!important}
.cart-item-art{background:#24151a!important}
.cart-summary{background:#17191e!important;border:1px solid #383039!important}
.cart-summary-note,.cart-profile-copy span{color:#a5a8b0!important}
.cart-remove{color:#e15a6c!important}
.profile-orbit,.cart-bag{filter:none!important}
.achievement-card{background:#17191e!important;border:1px solid #343039!important}
.achievement-card:after{display:none!important}
.achievement-card.locked{opacity:.55!important}
.achievement-progress{background:#0d0f12!important;border:1px solid #30333a!important}
.achievement-progress i{background:#c9233b!important;box-shadow:none!important}
.task-card{background:#17191e!important;border:1px solid #343039!important}
.task-card.task-done{background:#1a171a!important;border-color:#6b343e!important}
.task-icon{background:#2a171c!important}
.task-status,.leader-points{color:#df6877!important}
.leader-row{border-color:#292c32!important}
.leader-rank{background:#2b171c!important;color:#e7c2c7!important}
.case-roulette{border:1px solid #393039!important;background:#141519!important;box-shadow:none!important}
.case-roulette:before,.case-roulette:after{opacity:.4!important}
.roulette-pointer{background:#d33449!important;box-shadow:none!important}
.roulette-card{background:#1a1c21!important;border:1px solid #373a42!important;color:#eee!important}
.roulette-card.winner{border-color:#bd3448!important;background:#2b171d!important;box-shadow:inset 0 0 0 1px #8f2939!important}
.case-caption{color:#a7aab1!important}
.adminstat{background:#17191e!important;border:1px solid #343039!important}
.adminstat b{color:#e15a6c!important}
.adminitem{border-color:#30333a!important}
button,.primary,.smallbtn,.chip,.product,.panel,.modal{transition:background-color .16s ease,border-color .16s ease,transform .16s ease!important}
@media(min-width:760px){.hero{min-height:290px!important}.grid{grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:16px!important}}
@media(max-width:620px){.hero{min-height:230px!important}.promo-main,.promo-side{border-radius:14px!important}.product{border-radius:13px!important}}

/* Full-viewport layout across every Mini App screen */
html,body{width:100%!important;max-width:100%!important;min-height:100%!important;margin:0!important;overflow-x:hidden!important}
body{min-height:100dvh!important}
main{display:block!important;width:100%!important;max-width:none!important;min-height:100dvh!important;margin:0!important;padding:clamp(12px,2vw,26px) clamp(12px,2.4vw,34px) calc(92px + env(safe-area-inset-bottom))!important}
main>header,main>.hero,main>#status,main>.promo-grid,main>.livebar,main>.view{width:100%!important;max-width:none!important}
main>header{margin:0 0 16px!important;border-radius:12px!important}
main>.hero{margin:0 0 16px!important;min-height:clamp(190px,26vh,310px)!important;padding:clamp(22px,3vw,42px)!important;border-radius:14px!important}
main>.hero p{max-width:min(620px,80%)!important}
main>.promo-grid{grid-template-columns:repeat(3,minmax(0,1fr))!important;gap:14px!important}
main>.promo-main{grid-column:span 1!important;grid-row:auto!important;min-height:150px!important}
main>.promo-side{min-height:150px!important}
main>.livebar{margin:0 0 16px!important}
.view{width:100%!important;max-width:none!important;min-height:calc(100dvh - 190px)!important;margin:0!important}
.view>.grid{width:100%!important;max-width:none!important;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr))!important;gap:16px!important}
.view>.panel,.view>.profile-hero,.view>.cart-hero,.view>.premium-card,.view>.support-panel,.view>.sticker-teaser,.view>.sectionhead,.view>.adminstats,.view>.adminitem,.view>.task-list,.view>.achievement-grid{width:100%!important;max-width:none!important}
.view .profile-layout,.view .profile-grid,.view .admin-layout,.view .cart-layout{width:100%!important;max-width:none!important}
.view .panel,.view .profile-hero,.view .cart-hero,.view .premium-card,.view .support-panel{border-radius:13px!important}
.bottom{left:0!important;right:0!important;bottom:0!important;width:100vw!important;max-width:none!important;border-radius:0!important}
.nav{width:100%!important;max-width:none!important}
.modalback{padding:0!important}
.modalback.show .modal{width:100%!important;max-width:none!important;max-height:min(92dvh,100%)!important;border-radius:14px 14px 0 0!important}
@media(min-width:900px){
 main{padding-left:clamp(24px,3vw,52px)!important;padding-right:clamp(24px,3vw,52px)!important}
 .view>.grid{grid-template-columns:repeat(auto-fit,minmax(250px,1fr))!important}
 .view .adminstats{grid-template-columns:repeat(4,minmax(0,1fr))!important}
}
@media(max-width:700px){
 main{padding:10px 10px calc(88px + env(safe-area-inset-bottom))!important}
 main>.hero{min-height:210px!important;padding:22px 18px!important}
 main>.promo-grid{grid-template-columns:repeat(2,minmax(0,1fr))!important;gap:9px!important}
 main>.promo-main{grid-column:span 2!important;min-height:128px!important}
 main>.promo-side{min-height:94px!important}
 .view>.grid{grid-template-columns:repeat(2,minmax(0,1fr))!important;gap:10px!important}
 .view{min-height:calc(100dvh - 150px)!important}
 .modalback.show .modal{width:100vw!important;max-width:100vw!important;max-height:94dvh!important}
}
@media(max-width:380px){.view>.grid{grid-template-columns:1fr!important}}

/* VECTOR BLACK / GOLD — final unified palette */
:root{color-scheme:dark;--bg:#0b0b0c;--panel:#151515;--panel2:#1d1c19;--line:#39342a;--muted:#a9a39a;--white:#f4f1e9;--accent:#c5a15b;--cyan:#e2c47e;--vector-red:#c5a15b;--vector-deep:#765a2c;--gold:#c5a15b;--gold-bright:#e7ca83}
html,body{background:#0b0b0c!important;color:#f4f1e9!important}
body{background:radial-gradient(ellipse at 50% -18%,#8c6b2b30 0,transparent 42%),#0b0b0c!important}
body:before{display:none!important}
header{background:#121212!important;border-color:#39342a!important}
.brand{background:none!important;color:#f4f1e9!important;-webkit-text-fill-color:#f4f1e9!important}
.avatar{background:#292216!important;border-color:#8e713e!important;color:#f3dfb0!important;box-shadow:none!important}
.hero{background:linear-gradient(115deg,#292318,#171613 70%)!important;border:1px solid #6f5934!important;border-left:3px solid #c5a15b!important;box-shadow:0 12px 34px #0008!important}
.hero:after{color:#e7ca8318!important;text-shadow:none!important}
.hero .eyebrow,.profile-kicker{color:#d8b66d!important}
.hero h1{color:#f5f1e8!important;text-shadow:none!important}
.hero p{color:#c4beb2!important}
.primary,.smallbtn{background:linear-gradient(110deg,#e2c47e,#b38a43)!important;color:#17130b!important;border:1px solid #f0d99c!important;box-shadow:0 5px 16px #b58b3b24!important}
.primary:hover,.smallbtn:hover{background:#f0d99c!important}
.promo-main,.promo-side{background:linear-gradient(125deg,#302719,#1a1712 70%)!important;border:1px solid #6d5731!important;box-shadow:none!important}
.promo-main:after,.promo-side:after{color:#e7ca8318!important}
.promo-main span,.promo-side span{color:#c9bd9e!important}
.livepill{background:#1b1914!important;border-color:#63502e!important;color:#e8dfcb!important}
.livepill i{background:#c5a15b!important;box-shadow:0 0 8px #c5a15b66!important}
.search:focus,.field:focus{border-color:#c5a15b!important;box-shadow:0 0 0 2px #c5a15b22!important}
.chip.active{background:#c5a15b!important;color:#17130b!important;border-color:#e7ca83!important}
.product{background:#171614!important;border:1px solid #3c3528!important;box-shadow:0 7px 20px #0006!important}
.product:hover{border-color:#a98a50!important;box-shadow:0 10px 24px #0008!important}
.cover{background:radial-gradient(circle at 50% 34%,#51432b,#282117 60%,#15130f)!important}
.stocktag{background:#11100df0!important;border-color:#78613a!important;color:#f0e2c2!important}
.price b{color:#e1c17b!important}
.panel{background:#171614!important;border-color:#393329!important;box-shadow:none!important}
.notice{background:#1b1812!important;border-color:#5a482b!important;color:#d0c4aa!important}
.badge{background:#302719!important;border-color:#82683b!important;color:#ecd9ae!important}
.bottom{background:#10100ff5!important;border-color:#39342a!important;box-shadow:0 -5px 18px #0008!important}
.nav button.active{color:#f5f1e8!important;background:#282116!important;box-shadow:inset 0 -2px #c5a15b!important}
.nav button.active b{color:#e2c47e!important;filter:none!important}
.modal{background:#181714!important;border-color:#6a5532!important}
.empty-state,.cart-empty{border-color:#66522f!important;background:#171510!important;color:#eee7d7!important}
.empty-state .empty-symbol{background:#302719!important;border-color:#8a6d39!important;box-shadow:none!important}
.cart-hero,.profile-hero,.premium-card,.support-panel,.sticker-teaser{background:#1b1813!important;border-color:#5b482c!important;border-left:2px solid #c5a15b!important}
.cart-profile{background:#12110f!important;border-color:#403728!important}
.cart-profile-avatar{background:#3a2d18!important;color:#f4e7c7!important}
.cart-balance b,.cart-summary .row b{color:#e2c47e!important}
.cart-item,.cart-summary{background:#191713!important;border-color:#4a3c27!important}
.cart-item-art,.task-icon{background:#342918!important}
.cart-remove{color:#e2c47e!important}
.profile-orbit,.cart-bag{filter:none!important}
.achievement-card{background:#1a1814!important;border-color:#4e412d!important}
.achievement-progress{background:#100f0d!important;border-color:#67532f!important}
.achievement-progress i{background:linear-gradient(90deg,#a77e36,#e7ca83)!important;box-shadow:none!important}
.task-card,.task-card.task-done{background:#191713!important;border-color:#5b482d!important}
.task-status,.leader-points{color:#e2c47e!important}
.leader-row{border-color:#39342a!important}
.leader-rank{background:#3a2c18!important;color:#f0dfb8!important}
.case-roulette{border-color:#6e5730!important;background:#17140f!important;box-shadow:none!important}
.case-roulette:before{background:linear-gradient(90deg,#17140f,transparent)!important}
.case-roulette:after{background:linear-gradient(270deg,#17140f,transparent)!important}
.roulette-pointer{background:#e2c47e!important;box-shadow:0 0 9px #c5a15b88!important}
.roulette-card{background:#211c14!important;border-color:#5a482d!important;color:#f4eddd!important}
.roulette-card.winner{border-color:#e7ca83!important;background:#3a2d18!important;box-shadow:inset 0 0 0 1px #b38a43!important}
.case-caption{color:#c9bd9e!important}
.adminstat{background:#191713!important;border-color:#5a482d!important}
.adminstat b{color:#e2c47e!important}
.adminitem{border-color:#403728!important}
.holiday-banner{background:linear-gradient(120deg,#302719,#191610)!important;border-color:#6e5730!important;box-shadow:none!important}
.holiday-title{color:#f1dfb8!important}.holiday-sub{color:#c9bd9e!important}
.holiday-banner:before,.holiday-banner:after{color:#e7ca83!important}
.holiday-trees{filter:none!important}
.holiday-garland{filter:none!important}
.snow-layer span{color:#e7ca83!important;text-shadow:none!important}
button:focus-visible,input:focus-visible{outline:2px solid #e2c47e!important}
@media(prefers-reduced-motion:reduce){*,*:before,*:after{animation:none!important;transition:none!important}}
</style></head>
<body><main class="vector-shell"><header class="topbar"><div class="brand">VECTOR<span> / GIFTS</span></div><div class="top-links"><button onclick="showView('home')">Главная</button><button onclick="showView('catalog')">🎁 Каталог</button><button onclick="showView('case')">Кейсы</button><button onclick="showView('profile')">Профиль</button></div><div class="top-user"><span class="online-dot"></span><span id="topBalance">⭐</span><div class="avatar" id="avatar">V</div></div></header><section class="home-hero-grid"><div class="hero"><div class="eyebrow">VECTOR GIFTS · SPECIAL COLLECTION</div><h1>Подарки.<br><em>Твоя коллекция.</em></h1><p>Открывай каталог Telegram-подарков, собирай избранное и отправляй заявки прямо в Telegram.</p><button class="primary" onclick="showView('catalog')">Открыть каталог →</button><div class="hero-art">🎁<i>✦</i></div></div><div class="hero-side"><button class="side-promo side-gifts" onclick="showView('catalog')"><span class="side-copy"><b>Коллекция подарков</b><small>Новые позиции каталога</small><strong>Смотреть →</strong></span><span class="side-art">🎀</span></button><button class="side-promo side-daily" onclick="showView('case')"><span class="side-copy"><b>Ежедневный кейс</b><small>Бесплатный запуск каждый день</small><strong>Открыть →</strong></span><span class="side-art">🎁</span></button></div></section><div id="status">Подключаем Telegram…</div><div class="livebar"><div class="livepill"><i></i> VECTOR LIVE</div><div class="live-track"><div class="livepill">🎁 Коллекция Telegram-подарков</div><div class="livepill">⭐ Внутренние Звёзды</div><div class="livepill">✨ Бесплатный ежедневный кейс</div><div class="livepill">👥 Сообщество VECTOR</div><div class="livepill">🎁 Коллекция Telegram-подарков</div></div></div><section id="homeView" class="view active"><div class="sectionhead"><h2>Разделы VECTOR</h2><span class="muted">Всё в одном месте</span></div><div class="feature-grid"><button class="feature-card fc1" onclick="showView('catalog')"><span class="feature-meta">01 · COLLECTION</span><span class="feature-icon">🎁</span><b>Каталог подарков</b><small>Изучай коллекцию и выбирай подарки</small></button><button class="feature-card fc2" onclick="showView('case')"><span class="feature-meta">02 · DAILY</span><span class="feature-icon">🎲</span><b>Бесплатный кейс</b><small>Один бесплатный запуск в день</small></button><button class="feature-card fc3" onclick="showView('profile')"><span class="feature-meta">03 · QUESTS</span><span class="feature-icon">🏆</span><b>Задания</b><small>Прогресс и достижения</small></button><button class="feature-card fc4" onclick="showView('cart')"><span class="feature-meta">04 · CHECKOUT</span><span class="feature-icon">🛒</span><b>Корзина</b><small>Проверь выбранные подарки</small></button><button class="feature-card fc5" onclick="showView('profile')"><span class="feature-meta">05 · COMMUNITY</span><span class="feature-icon">👥</span><b>Сообщество</b><small>Друзья и рейтинг участников</small></button><button class="feature-card fc6" onclick="showView('profile')"><span class="feature-meta">06 · PROFILE</span><span class="feature-icon">👤</span><b>Твой профиль</b><small>Баланс, история и настройки</small></button></div><div class="sectionhead"><h2>Популярные подарки</h2><span class="muted" id="homeCount"></span></div><div id="featured" class="grid"></div><div class="notice">Звёзды — внутренние бонусы VECTOR, не Telegram Stars и не деньги. Заявки обрабатываются администрацией.</div></section><section id="catalogView" class="view"><div class="sectionhead"><h2>Магазин VECTOR</h2><span class="muted" id="count"></span></div><div class="sticker-teaser"><div class="sticker-teaser-icon">🎁</div><div class="eyebrow">VECTOR ORIGINAL COLLECTION</div><h3>Стикерпак VECTOR GIFTS</h3><p>Открой нашу авторскую коллекцию стикеров прямо в Telegram.</p><a class="smallbtn" href="https://t.me/addstickers/stikery_cdae_by_fStikBot" target="_blank" rel="noopener">✨ Открыть стикерпак</a></div><input class="search" id="search" placeholder="⌕  Поиск подарков"><div class="chips" id="chips"></div><div id="catalog" class="grid"></div></section>
<section id="cartView" class="view"><div class="cart-hero"><div class="cart-hero-top"><span class="eyebrow">VECTOR / CHECKOUT</span><span class="cart-bag">🛍️</span></div><h2>Твоя корзина</h2><p>Любимые подарки уже почти у тебя. Проверь состав и баланс перед отправкой заявки.</p><div class="cart-profile"><div class="cart-profile-avatar" id="cartAvatar">👤</div><div class="cart-profile-copy"><b id="cartUserName">Твой профиль</b><span id="cartUserId">Участник VECTOR</span></div><div class="cart-balance"><small>БАЛАНС</small><b><span id="cartBalance">0</span> ⭐</b></div></div></div><div class="sectionhead"><h2>Выбранные подарки</h2><span class="muted" id="cartCount">0 товаров</span></div><div class="cart-items" id="cartItems"><div class="cart-empty"><span>🎁</span><b>Корзина ждёт подарки</b><p>Добавь понравившиеся стикеры из каталога — они появятся здесь.</p><button class="smallbtn" onclick="showView('catalog')">Открыть каталог</button></div></div><div class="cart-summary"><div class="row"><span class="muted">Итого к обмену</span><b id="cartTotal">0 ⭐</b></div><div class="cart-summary-note">⭐ Звёзды — внутренние бонусы VECTOR, не Telegram Stars и не деньги. Списание происходит только при отправке заявки.</div><button class="primary cart-submit" style="width:100%" onclick="submitCart()">Отправить заявку <span>→</span></button><button class="cart-continue" onclick="showView('catalog')">← Продолжить выбор</button></div></section>
<section id="profileView" class="view"><div class="profile-hero"><div class="profile-orbit">⭐</div><div class="profile-avatar" id="profileAvatar">V</div><div class="profile-kicker">VECTOR MEMBER</div><h1 id="profileName">—</h1><div class="profile-id" id="profileId"></div><div class="profile-level">✨ УЧАСТНИК СООБЩЕСТВА</div></div><div class="profile-stats"><div class="profile-stat"><span>⭐</span><small>Звёзды</small><b id="profilePoints">0</b></div><div class="profile-stat"><span>👥</span><small>Друзья</small><b id="profileInvited">0</b></div></div><div class="sectionhead"><h2>🏆 Достижения</h2><span class="muted">Твой прогресс</span></div><div class="achievement-grid" id="achievementGrid"><div class="achievement-card"><span>✨</span><b>Новичок</b><small>Загружаем прогресс…</small></div></div><div class="sectionhead"><h2>📋 Задания</h2><span class="muted">Активность сообщества</span></div><div class="task-list" id="taskList"><div class="muted">Загружаем задания…</div></div><div class="sectionhead"><h2>🌟 Лидеры VECTOR</h2><span class="muted">Топ участников</span></div><div class="leaderboard panel" id="leaderboard"><div class="muted">Загружаем рейтинг…</div></div><div class="premium-wrap"><div class="sectionhead"><h2>⭐ Твой стиль</h2><span class="muted">VIP / PLUS</span></div><div class="premium-card"><div class="premium-top"><span class="premium-tag">VECTOR VIP</span><span class="premium-tag plus">VECTOR PLUS</span></div><h2>Профиль с характером</h2><p class="muted">Значки, рамки, темы и особые статусы — персонализируй свой профиль.</p><div class="premium-plans"><div class="premium-plan"><b>VIP</b><span>Значок и рамки профиля</span><button class="primary" onclick="premiumInfo('VIP')">Подробнее</button></div><div class="premium-plan"><b>PLUS</b><span>VIP + темы и статусы</span><button class="primary" onclick="premiumInfo('PLUS')">Подробнее</button></div></div><div class="muted premium-note">Покупка пока не подключена. Никаких списаний.</div></div><div class="panel profile-themes"><b>Предпросмотр тем</b><div class="theme-actions"><button class="chip" onclick="previewPremiumTheme('blue')">💎 Синяя</button><button class="chip" onclick="previewPremiumTheme('silver')">💎 Серебряная</button><button class="chip" onclick="previewPremiumTheme('reset')">Сбросить</button></div></div></div><div class="panel profile-ref"><div class="sectionhead"><h2>Пригласить друга</h2><span>🎁</span></div><p class="muted">Поделись ссылкой. За нового участника начисляется 1 звезда — внутренний бонус проекта.</p><input class="field" id="refLink" readonly value=""><button class="primary" style="width:100%" onclick="copyReferral()">Скопировать ссылку</button></div><div class="sectionhead"><h2>История заявок</h2></div><div class="panel" id="orders"><div class="muted">Загружаем историю…</div></div></section>
<section id="supportView" class="view"><div class="sectionhead"><h2>Поддержать VECTOR</h2><span class="muted">COMMUNITY</span></div><div class="support-panel"><div class="eyebrow">VECTOR GIFTS PROJECT</div><h2>Проект растёт благодаря участникам.</h2><p>Пока приём денежных донатов не подключён. Поддержать проект можно бесплатно: рассказать о нём друзьям и открыть наш стикерпак.</p><button class="primary" style="width:100%;margin:8px 0" onclick="showView('profile')">Пригласить друга</button><a class="smallbtn" style="display:flex;align-items:center;justify-content:center;margin-top:8px" href="https://t.me/addstickers/stikery_cdae_by_fStikBot" target="_blank" rel="noopener">Открыть стикерпак VECTOR</a></div><div class="notice" style="margin-top:12px">Звёзды — внутренние бонусы проекта. Это не Telegram Stars, не деньги и не средство оплаты.</div></section>
<section id="adminView" class="view"><div class="sectionhead"><h2>⚙️ Админ-панель</h2><span class="badge">OWNER ONLY</span></div><div class="panel"><h3 id="formTitle">Добавить товар</h3><form id="giftForm"><input id="giftId" type="hidden"><label class="label">Название</label><input class="field" id="giftName" maxlength="120" required><label class="label">Описание</label><textarea class="field" id="giftDesc" rows="2" maxlength="500"></textarea><label class="label">Цена в Звёздах</label><input class="field" id="giftPrice" type="number" min="1" value="13" required><label class="label">Количество</label><input class="field" id="giftStock" type="number" min="0" value="0" required><label class="label">Ссылка на изображение</label><input class="field" id="giftImage" type="url"><p><label><input id="giftActive" type="checkbox" checked> Показывать в каталоге</label></p><button class="primary" style="width:100%">Сохранить товар</button></form></div><div class="panel"><h3>Заявки и товары</h3><div id="adminData"></div></div></section>
<section id="caseView" class="view"><div class="sectionhead"><h2>🎁 Бесплатный кейс</h2><span class="muted">1 РАЗ В ДЕНЬ</span></div><div class="panel"><div class="eyebrow">VECTOR DAILY DROP</div><h2 style="font-size:27px;margin:12px 0">Крути рулетку</h2><p class="muted" style="line-height:1.7">Один бесплатный запуск в день. Кейс доступен без обязательных подписок. Награды — внутренняя виртуальная механика.</p><div class="row" style="margin:15px 0"></div><div class="case-roulette"><div class="roulette-pointer"></div><div class="roulette-track" id="rouletteTrack"><div class="roulette-card"><span class="roulette-icon">🎁</span><span class="roulette-label">Ждёт тебя</span></div></div></div><div class="case-caption" id="caseCaption">Нажми кнопку, чтобы запустить рулетку</div><button class="primary" id="openCaseBtn" style="width:100%" onclick="openMiniCase()">Крутить рулетку</button><div id="caseResult" class="notice" style="display:none;margin-top:14px"></div></div></section>
</main>
<nav class="bottom"><div class="nav"><button class="active" data-view="home" onclick="showView('home')" type="button"><b>🏠</b>Главная</button><button data-view="catalog" onclick="showView('catalog')" type="button"><b>🛍</b>Магазин</button><button data-view="case" onclick="showView('case')" type="button"><b>✨</b>Кейс</button><button data-view="cart" onclick="showView('cart')" type="button"><b>🛒</b>Корзина <span id="navCart">0</span></button><button data-view="profile" onclick="showView('profile')" type="button"><b>👤</b>Профиль</button></div></nav>
<div class="modalback" id="modal" onclick="if(event.target===this)closeModal()"><div class="modal" id="modalBody"></div></div>
<script>
var tg=window.Telegram&&window.Telegram.WebApp;if(tg){tg.ready();tg.expand();try{if(tg.requestFullscreen)tg.requestFullscreen();tg.setHeaderColor("#0b0b0c");tg.setBackgroundColor("#0b0b0c")}catch(e){}}
var initData=tg?tg.initData:"",statusEl=document.getElementById("status"),allItems=[],cart={},currentUser=null,isOwner=false,activeCategory="Все";
function api(path,method,body){return fetch(path,{method:method||"GET",headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},body:body?JSON.stringify(body):undefined}).then(function(r){return r.json().then(function(d){if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"Ошибка запроса");return d})})}
function esc(s){return String(s||"").replace(/[&<>"']/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]})}
function showView(name){var target=document.getElementById(name+"View");if(!target)return;document.querySelectorAll(".view").forEach(function(v){v.classList.toggle("active",v===target)});document.querySelectorAll(".nav [data-view]").forEach(function(b){b.classList.toggle("active",b.dataset.view===name)});if(name==="profile"){loadOrders();loadProfileStats()}if(name==="cart")renderCart();if(name==="catalog")renderCatalog();try{if(tg&&tg.HapticFeedback)tg.HapticFeedback.selectionChanged()}catch(e){}window.scrollTo({top:0,behavior:"instant"})}
function rouletteInfo(prize){var p=String(prize||"");if(p.indexOf("Ничего")===0)return {icon:"❌",label:"Ничего"};if(p.indexOf("+1")===0)return {icon:"⭐",label:"+1 звезда"};if(p.indexOf("+5")===0)return {icon:"⭐",label:"+5 звёзд"};if(p.indexOf("Мишка")>=0)return {icon:"🧸",label:"Мишка"};if(p.indexOf("Ракета")>=0)return {icon:"🚀",label:"Ракета"};if(p.indexOf("Алмаз")>=0)return {icon:"💎",label:"Алмаз"};return {icon:"🎁",label:p}}
function rouletteCard(item){return '<div class="roulette-card"><span class="roulette-icon">'+item.icon+'</span><span class="roulette-label">'+esc(item.label)+'</span></div>'}
function waitMs(ms){return new Promise(function(resolve){setTimeout(resolve,ms)})}
async function spinRoulette(prize){var track=document.getElementById("rouletteTrack"),caption=document.getElementById("caseCaption"),info=rouletteInfo(prize);var pool=[{icon:"❌",label:"Ничего"},{icon:"⭐",label:"+1 звезда"},{icon:"⭐",label:"+5 звёзд"},{icon:"🧸",label:"Мишка"},{icon:"🚀",label:"Ракета"},{icon:"💎",label:"Алмаз"},{icon:"🎁",label:"Подарок"},{icon:"🏆",label:"Трофей"},{icon:"🌸",label:"Цветок"},{icon:"❤️",label:"Сердце"}];var items=[];for(var i=0;i<18;i++)items.push(pool[Math.floor(Math.random()*pool.length)]);var winIndex=15;items[winIndex]=info;track.innerHTML=items.map(rouletteCard).join("");track.style.transition="none";track.style.transform="translateX(0)";track.children[winIndex].classList.add("winner");track.children[winIndex].classList.remove("winner");void track.offsetWidth;var target=track.children[winIndex];var distance=target.offsetLeft+target.offsetWidth/2-track.parentElement.clientWidth/2;track.style.transition="transform 4.8s cubic-bezier(.08,.72,.12,1)";track.style.transform="translateX(-"+Math.max(0,distance)+"px)";caption.textContent="Рулетка крутится…";await waitMs(4950);target.classList.add("winner");caption.textContent="Выпала награда: "+info.label;if(tg&&tg.HapticFeedback){try{tg.HapticFeedback.notificationOccurred("success")}catch(e){}}}
function renderMiniSponsors(links){var box=document.getElementById("caseResult");box.style.display="block";box.classList.remove("case-result-win");box.innerHTML="<b>Задания спонсоров</b><p>Открой активные задания, выполни их и нажми проверку.</p>"+links.map(function(link,i){return '<p><a href="'+esc(link)+'" target="_blank" rel="noopener" style="color:#9fe7ff">Открыть спонсора '+(i+1)+' 💎</a></p>'}).join("")+'<button class="primary" style="width:100%" onclick="checkMiniSponsors()">Проверить задания</button>'}
async function checkMiniSponsors(){var box=document.getElementById("caseResult");box.textContent="Проверяем задания…";try{var d=await api("/api/miniapp/sponsors/check","POST",{});if(d.completed){box.textContent="Задания подтверждены. Открываем кейс…";await openMiniCase()}else{renderMiniSponsors(d.remaining||[])}}catch(e){box.textContent=e.message}}
async function openMiniCase(){var btn=document.getElementById("openCaseBtn"),box=document.getElementById("caseResult"),caption=document.getElementById("caseCaption");btn.disabled=true;btn.textContent="Запуск…";box.style.display="none";caption.textContent="Проверяем подписку и доступность кейса…";try{var d=await api("/api/miniapp/case","POST",{});if(d.needs_sponsors){renderMiniSponsors(d.sponsors||[]);caption.textContent="Сначала выполни задания спонсоров";return}await spinRoulette(d.prize);box.style.display="block";box.classList.add("case-result-win");box.textContent="🎁 Выпало: "+d.prize+" · звёзды: "+d.points+" · баланс: "+d.total;loadProfileStats()}catch(e){caption.textContent="Не удалось открыть кейс";box.style.display="block";box.classList.remove("case-result-win");box.textContent=e.message}finally{btn.disabled=false;btn.textContent="Крутить рулетку"}}

function giftEmoji(g){var t=(g.title||"").toLowerCase();if(t.indexOf("мишка")>=0||t.indexOf("игруш")>=0)return "🎁";if(t.indexOf("цвет")>=0||t.indexOf("роз")>=0||t.indexOf("букет")>=0)return "✿";if(t.indexOf("звезд")>=0)return "⭐";if(t.indexOf("серд")>=0)return "💎";if(t.indexOf("nft")>=0||t.indexOf("цифр")>=0)return "💎";if(t.indexOf("торт")>=0)return "💎";if(t.indexOf("рак")>=0)return "💎";return "🎁"}function photo(g){var url=esc(g.image_url||"");var fmt=String(g.telegram_sticker_format||"static").toLowerCase();if(!url)return '<div class="gift-art"><span>'+giftEmoji(g)+'</span></div>';if(fmt==="animated")return '<div class="gift-live gift-live-animated" data-sticker="'+url+'"><span class="sticker-fallback">'+giftEmoji(g)+'</span></div>';if(fmt==="video")return '<video class="gift-live gift-live-video" src="'+url+'" autoplay loop muted playsinline preload="auto" onerror="this.outerHTML=\'<div class=&quot;gift-art&quot;><span>🎁</span></div>\'"></video>';return '<img class="gift-static" src="'+url+'" alt="'+esc(g.title)+'" loading="eager" onerror="this.outerHTML=\'<div class=&quot;gift-art&quot;><span>🎁</span></div>\'">';}
function startLiveStickers(){document.querySelectorAll(".gift-live-animated[data-sticker]").forEach(function(el){if(el.dataset.loaded)return;el.dataset.loaded="1";var src=el.dataset.sticker;if(!window.lottie){el.classList.add("sticker-load-failed");return}fetch(src,{cache:"force-cache"}).then(function(response){if(!response.ok)throw Error("Sticker request failed");return response.json()}).then(function(animationData){el.innerHTML="";window.lottie.loadAnimation({container:el,renderer:"svg",loop:true,autoplay:true,animationData:animationData,rendererSettings:{preserveAspectRatio:"xMidYMid meet"}})}).catch(function(){el.classList.add("sticker-load-failed");el.innerHTML='<span class="sticker-fallback">🎁</span>'})})}
function card(g){return '<article class="product"><div class="cover" onclick="openProduct('+g.id+')">'+photo(g)+'<span class="stocktag">В НАЛИЧИИ · '+g.stock+'</span></div><div class="productbody"><h3>'+esc(g.title)+'</h3><div class="desc">'+esc(g.description)+'</div><div class="price"><b>'+g.price_stars+' ⭐</b><span class="muted">VECTOR PICK</span></div><button class="smallbtn" onclick="openProduct('+g.id+')">Подробнее</button></div></article>'}
function renderFeatured(){var items=allItems.slice(0,4);document.getElementById("featured").innerHTML=items.length?items.map(card).join(""):'<div class="panel muted">Коллекция скоро появится — новые подарки уже готовятся.</div>';document.getElementById("homeCount").textContent=allItems.length+" позиций"}
function categories(){var names=["Все"];allItems.forEach(function(g){var t=(g.title||"").toLowerCase();var n=t.indexOf("nft")>=0?"NFT":t.indexOf("роз")>=0?"Цветы":t.indexOf("мишка")>=0?"Игрушки":"Подарки";if(names.indexOf(n)<0)names.push(n)});document.getElementById("chips").innerHTML=names.map(function(n){return '<button type="button" class="chip '+(n===activeCategory?"active":"")+'" data-category="'+n+'">'+n+'</button>'}).join("");document.getElementById("chips").querySelectorAll("[data-category]").forEach(function(b){b.addEventListener("click",function(){setCategory(b.getAttribute("data-category"))})})}
function setCategory(n){activeCategory=n;categories();renderCatalog()}
function renderCatalog(){var q=(document.getElementById("search").value||"").toLowerCase();var list=allItems.filter(function(g){var category=(g.title||"").toLowerCase().indexOf("nft")>=0?"NFT":(g.title||"").toLowerCase().indexOf("роз")>=0?"Цветы":(g.title||"").toLowerCase().indexOf("мишка")>=0?"Игрушки":"Подарки";return (activeCategory==="Все"||category===activeCategory)&&((g.title+" "+g.description).toLowerCase().indexOf(q)>=0)});document.getElementById("count").textContent=list.length+" товаров";document.getElementById("catalog").innerHTML=list.length?list.map(card).join(""):'<div class="panel muted">Ничего не найдено. Попробуй изменить запрос или категорию.</div>'}
document.getElementById("search").addEventListener("input",renderCatalog);
function openProduct(id){var g=allItems.find(function(x){return x.id===id});if(!g)return;document.getElementById("modalBody").innerHTML='<div class="modalcover">'+photo(g)+'</div><div class="eyebrow">VECTOR COLLECTION</div><h2>'+esc(g.title)+'</h2><p class="muted" style="line-height:1.6">'+esc(g.description||"Подарок из коллекции VECTOR GIFTS.")+'</p><div class="row" style="margin:18px 0"><b>'+g.price_stars+' ⭐</b><span class="muted">В наличии: '+g.stock+'</span></div><button class="primary" style="width:100%" onclick="addCart('+g.id+');closeModal()">Добавить в корзину</button><button class="smallbtn dark" style="margin-top:8px" onclick="closeModal()">Закрыть</button>';document.getElementById("modal").classList.add("show")}
function closeModal(){document.getElementById("modal").classList.remove("show")}
function addCart(id){cart[id]=1;renderCart();statusEl.textContent="Добавлено в корзину";if(tg&&tg.HapticFeedback)tg.HapticFeedback.impactOccurred("light")}
function changeQty(id,delta){if(delta<0)delete cart[id];else cart[id]=1;renderCart()}
function renderCart(){var ids=Object.keys(cart);var total=0,count=0;var html=ids.map(function(id){var g=allItems.find(function(x){return x.id===Number(id)});if(!g)return"";total+=g.price_stars*cart[id];count+=cart[id];return '<article class="cart-item"><div class="cart-item-art">'+photo(g)+'</div><div class="cart-item-info"><b>'+esc(g.title)+'</b><span>'+g.price_stars+' ⭐ · VECTOR GIFT</span><small>В наличии: '+g.stock+'</small><button class="cart-remove" onclick="changeQty('+id+',-1)">Убрать из корзины</button></div><strong class="cart-item-price">'+g.price_stars+' ⭐</strong></article>'}).join("");var box=document.getElementById("cartItems");box.innerHTML=html||'<div class="cart-empty"><span>🎁</span><b>Корзина ждёт подарки</b><p>Добавь понравившиеся стикеры из каталога — они появятся здесь.</p><button class="smallbtn" onclick="showView(\'catalog\')">Открыть каталог</button></div>';document.getElementById("cartTotal").textContent=total+" ⭐";document.getElementById("cartCount").textContent=count+" товаров";document.getElementById("navCart").textContent=count;var balance=document.getElementById("profilePoints").textContent||"0";document.getElementById("cartBalance").textContent=balance;document.getElementById("cartUserName").textContent=currentUser&&currentUser.first_name?currentUser.first_name:"Твой профиль";document.getElementById("cartUserId").textContent=currentUser?"Участник VECTOR · ID "+currentUser.id:"Участник VECTOR";document.getElementById("cartAvatar").textContent=currentUser&&currentUser.first_name?currentUser.first_name.trim().charAt(0).toUpperCase():"👤";var submit=document.querySelector(".cart-submit");if(submit)submit.disabled=!count}
async function submitCart(){var ids=Object.keys(cart);if(!ids.length){statusEl.textContent="Сначала добавь товары в корзину.";return}var sent=0;try{for(var i=0;i<ids.length;i++){for(var j=0;j<cart[ids[i]];j++){await api("/api/miniapp/request","POST",{gift_id:Number(ids[i])});sent++}}}catch(e){statusEl.textContent=(e.message||"Не удалось оформить обмен.")+(sent?" Уже создано заявок: "+sent+". ":" ")+"Проверь историю заявок.";await loadProfileStats();await loadOrders();return}cart={};renderCart();await loadProfileStats();await loadOrders();statusEl.textContent="Обмен оформлен! Звёзды списаны, заявка отправлена администратору.";showView("profile")}
function loadOrders(){if(!initData)return;api("/api/miniapp/orders").then(function(d){document.getElementById("orders").innerHTML=d.requests.length?d.requests.map(function(r){return '<div class="listrow"><div class="row"><b>'+esc(r.title)+'</b><span class="badge">'+esc(r.status_label)+'</span></div><div class="muted">Заявка #'+r.id+'</div></div>'}).join(""):'<div class="muted">Заявок пока нет.</div>'}).catch(function(e){document.getElementById("orders").textContent=e.message})}
function loadProfileStats(){if(!initData)return;api("/api/miniapp/engagement").then(function(d){document.getElementById("profilePoints").textContent=d.points;document.getElementById("profileInvited").textContent=d.invited;document.getElementById("refLink").value=d.referral_link;var ag=document.getElementById("achievementGrid");if(ag)ag.innerHTML=(d.achievements||[]).map(function(a){var progress=Math.max(0,Math.min(100,Number(a.progress)||0));return '<div class="achievement-card '+(a.done?'':'locked')+'"><span>'+a.icon+'</span><b>'+esc(a.title)+(a.done?' ✓':'')+'</b><small>'+esc(a.description)+'</small><div class="achievement-progress"><i style="width:'+progress+'%"></i></div></div>'}).join("");var tl=document.getElementById("taskList");if(tl)tl.innerHTML=(d.tasks||[]).map(function(t){var progress=Math.max(0,Math.min(100,Number(t.progress)||0));return '<div class="task-card '+(t.done?'task-done':'')+'"><div class="task-icon">'+t.icon+'</div><div class="task-copy"><b>'+esc(t.title)+'</b><small>'+esc(t.description)+'</small><div class="achievement-progress"><i style="width:'+progress+'%"></i></div></div><span class="task-status">'+(t.done?'✓':'›')+'</span></div>'}).join("");var lb=document.getElementById("leaderboard");if(lb)lb.innerHTML=(d.leaderboard||[]).length?(d.leaderboard||[]).map(function(p,i){return '<div class="leader-row"><span class="leader-rank">'+(i===0?'👑':i+1)+'</span><span class="leader-name">'+esc(p.name)+'</span><span class="leader-points">'+p.points+' ⭐</span></div>'}).join(""):'<div class="muted">Рейтинг появится, когда участники начнут получать Звёзды.</div>';if(document.getElementById("cartBalance"))document.getElementById("cartBalance").textContent=d.points}).catch(function(e){statusEl.textContent=e.message})}
function premiumInfo(plan){statusEl.textContent=plan+" будет доступен после подключения официальной оплаты. Сейчас списаний нет."}function previewPremiumTheme(theme){document.body.classList.remove("premium-blue","premium-silver");if(theme==="blue")document.body.classList.add("premium-blue");if(theme==="silver")document.body.classList.add("premium-silver");statusEl.textContent=theme==="reset"?"Оформление сброшено":"Предпросмотр темы включён"}
function copyReferral(){var el=document.getElementById("refLink");el.select();el.setSelectionRange(0,99999);try{document.execCommand("copy");statusEl.textContent="Ссылка скопирована"}catch(e){statusEl.textContent="Выдели ссылку и скопируй её вручную"}}

function editGift(id){var g=adminGifts.find(function(x){return x.id===id});if(!g)return;document.getElementById("giftId").value=g.id;document.getElementById("giftName").value=g.title;document.getElementById("giftDesc").value=g.description;document.getElementById("giftPrice").value=g.price_stars;document.getElementById("giftStock").value=g.stock;document.getElementById("giftImage").value=g.image_url;document.getElementById("giftActive").checked=g.active;document.getElementById("formTitle").textContent="Редактировать #"+g.id;showView("admin");window.scrollTo(0,0)}
function setRequest(id,s){api("/api/miniapp/admin/requests/"+id,"POST",{status:s}).then(loadAdmin).catch(function(e){statusEl.textContent=e.message})}
var adminGifts=[];function loadAdmin(){return Promise.all([api("/api/miniapp/admin"),api("/api/miniapp/admin/stats")]).then(function(all){var d=all[0],st=all[1];adminGifts=d.gifts;var h='<div class="adminstats"><div class="adminstat"><b>'+st.users+'</b><span>Пользователи</span></div><div class="adminstat"><b>'+st.case_opens+'</b><span>Открытия кейса</span></div><div class="adminstat"><b>'+st.referrals+'</b><span>Приглашения</span></div><div class="adminstat"><b>'+st.pending+'</b><span>Заявки ожидают</span></div></div><div class="adminitem"><b>Рекламная статистика</b><p class="muted">Пока доступны фактические показатели проекта: аудитория, открытия кейса, приглашения и заявки. Показы и клики рекламы начнут считаться после запуска рекламных размещений.</p><div class="muted">Всего заявок: '+st.requests+' · Участников кейса: '+st.case_users+' · Товаров: '+st.gifts+' · Звёзд на балансах: '+st.virtual_points+'</div></div><h4>Заявки</h4>';h+=d.requests.length?d.requests.map(function(r){return '<div class="adminitem"><b>#'+r.id+" · "+esc(r.title)+'</b><div class="muted">ID '+r.telegram_id+" · "+esc(r.status)+'</div>'+(r.status==="pending"?'<div class="actions"><button class="smallbtn" onclick="setRequest('+r.id+',&quot;approved&quot;)">Одобрить</button><button class="smallbtn dark" onclick="setRequest('+r.id+',&quot;rejected&quot;)">Отклонить</button></div>':r.status==="approved"?'<button class="smallbtn" onclick="setRequest('+r.id+',&quot;delivered&quot;)">Выдано</button>':"")+"</div>"}).join(""):'<div class="muted">Заявок пока нет</div>';h+="<h4>Товары</h4>";h+=d.gifts.map(function(g){return '<div class="adminitem"><div class="row"><b>'+esc(g.title)+'</b><span class="badge">'+(g.active?"Активен":"Скрыт")+'</span></div><div class="muted">'+g.price_stars+' ⭐ · остаток '+g.stock+'</div><button class="smallbtn dark" style="margin-top:8px" onclick="editGift('+g.id+')">Изменить</button></div>'}).join("");document.getElementById("adminData").innerHTML=h})}
document.getElementById("giftForm").addEventListener("submit",function(e){e.preventDefault();var p={id:Number(document.getElementById("giftId").value)||null,title:document.getElementById("giftName").value,description:document.getElementById("giftDesc").value,price_stars:Number(document.getElementById("giftPrice").value),stock:Number(document.getElementById("giftStock").value),image_url:document.getElementById("giftImage").value,active:document.getElementById("giftActive").checked};api("/api/miniapp/admin/gifts","POST",p).then(function(){e.target.reset();document.getElementById("giftId").value="";document.getElementById("giftPrice").value=13;return refresh()}).catch(function(err){statusEl.textContent=err.message})});
async function refresh(){var d=await api("/api/miniapp/catalog");allItems=d.items;renderFeatured();categories();renderCatalog();renderCart();if(isOwner)await loadAdmin()}
async function init(){if(!initData){statusEl.textContent="Не получены данные Telegram. Открой приложение кнопкой Web App в боте.";return}try{var me=await api("/api/miniapp/me");currentUser=me;isOwner=!!me.is_owner;document.getElementById("avatar").textContent=(me.first_name||"V").charAt(0).toUpperCase();document.getElementById("profileName").textContent=me.first_name||"Пользователь";document.getElementById("profileId").textContent="Участник VECTOR GIFTS · ID "+me.id;document.getElementById("profileAvatar").textContent=(me.first_name||"V").trim().charAt(0).toUpperCase();function applyTelegramAvatar(node){if(!node)return;var photo=me.photo_url;if(photo){node.innerHTML='<img src="'+esc(photo)+'" alt="Фото профиля" referrerpolicy="no-referrer">';node.classList.add("has-photo")}}applyTelegramAvatar(document.getElementById("avatar"));applyTelegramAvatar(document.getElementById("profileAvatar"));applyTelegramAvatar(document.getElementById("cartAvatar"));document.getElementById("cartUserName").textContent=me.first_name||"Твой профиль";document.getElementById("cartUserId").textContent="Участник VECTOR · ID "+me.id;await refresh();loadProfileStats();if(isOwner){var b=document.createElement("button");b.className="primary";b.type="button";b.style.width="100%";b.style.margin="12px 0";b.textContent="⚙️ Открыть админ-панель";b.onclick=function(){showView("admin")};document.getElementById("profileView").appendChild(b)}statusEl.textContent="Магазин подключён · "+(isOwner?"режим владельца":"добро пожаловать")}catch(e){statusEl.textContent=e.message}}
new MutationObserver(startLiveStickers).observe(document.body,{childList:true,subtree:true});
startLiveStickers();
init();
</script></body></html>"""


security = HTTPBasic()


def require_admin(credentials: HTTPBasicCredentials = Depends(security)):
    valid_user = hmac.compare_digest(credentials.username.encode(), b"vector")
    valid_pass = bool(ADMIN_PASSWORD) and hmac.compare_digest(credentials.password.encode(), ADMIN_PASSWORD.encode())
    if not (valid_user and valid_pass):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required",
                            headers={"WWW-Authenticate": "Basic"})
    return credentials.username


def csrf_token() -> str:
    minute = str(int(datetime.now(timezone.utc).timestamp()) // 60)
    return hmac.new(ADMIN_PASSWORD.encode(), minute.encode(), hashlib.sha256).hexdigest()


def csrf_valid(token: str) -> bool:
    current = int(datetime.now(timezone.utc).timestamp()) // 60
    return any(hmac.compare_digest(token, hmac.new(ADMIN_PASSWORD.encode(), str(m).encode(), hashlib.sha256).hexdigest())
               for m in (current, current - 1))


TELEGRAM_CATALOG_GIFTS = {
    "5170145012310081615": 15,
    "5170233102089322756": 15,
    "5170250947678437525": 25,
    "5168103777563050263": 25,
    "5170144170496491616": 50,
    "5170314324215857265": 50,
    "5170564780938756245": 50,
    "5168043875654172773": 100,
    "5170690322832818290": 100,
    "5170521118301225164": 100,
    "6028601630662853006": 50,
}


async def sync_telegram_gifts_to_catalog():
    if not bot:
        return
    try:
        available = await bot.get_available_gifts()
        by_id = {gift.id: gift for gift in available.gifts}
        added_or_updated = 0
        async with Session() as session:
            for index, (gift_id, internal_price) in enumerate(TELEGRAM_CATALOG_GIFTS.items(), start=1):
                tg_gift = by_id.get(gift_id)
                if tg_gift is None or not getattr(tg_gift, "sticker", None):
                    log.warning("Telegram Gift %s is not currently available; skipped catalog sync", gift_id)
                    continue
                item = await session.scalar(select(GiftItem).where(GiftItem.telegram_gift_id == gift_id))
                stock = getattr(tg_gift, "remaining_count", None)
                if stock is None:
                    stock = 10000
                values = {
                    "title": f"Telegram Gift #{index}",
                    "description": f"Оригинальный Telegram Gift. ID: {gift_id}. Обмен за внутренние Звёзды; выдача после проверки администратором.",
                    "stock": max(0, int(stock)),
                    "price_stars": internal_price,
                    "image_url": f"/api/telegram-gifts/{gift_id}/image",
                    "telegram_sticker_file_id": tg_gift.sticker.file_id,
                    "telegram_sticker_format": str(getattr(getattr(tg_gift.sticker, "format", "static"), "value", getattr(tg_gift.sticker, "format", "static"))),
                    "active": True,
                }
                if item is None:
                    session.add(GiftItem(telegram_gift_id=gift_id, **values))
                else:
                    for key, value in values.items():
                        setattr(item, key, value)
                added_or_updated += 1
            await session.commit()
        log.info("Telegram gift catalog synced: %s entries", added_or_updated)
    except Exception:
        log.exception("Could not sync Telegram gifts into catalog")


@asynccontextmanager
async def lifespan(app: FastAPI):
    global bot, WEBHOOK_ACTIVE
    WEBHOOK_ACTIVE = False
    if DATA_READY:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            columns = await conn.run_sync(lambda sync_conn: [c["name"] for c in inspect(sync_conn).get_columns("gift_items")])
            if "price_stars" not in columns:
                await conn.execute(text("ALTER TABLE gift_items ADD COLUMN price_stars INTEGER NOT NULL DEFAULT 13"))
            if "image_url" not in columns:
                await conn.execute(text("ALTER TABLE gift_items ADD COLUMN image_url VARCHAR(1000) NOT NULL DEFAULT ''"))
            if "telegram_gift_id" not in columns:
                await conn.execute(text("ALTER TABLE gift_items ADD COLUMN telegram_gift_id VARCHAR(128)"))
            if "telegram_sticker_file_id" not in columns:
                await conn.execute(text("ALTER TABLE gift_items ADD COLUMN telegram_sticker_file_id VARCHAR(512) NOT NULL DEFAULT ''"))
            if "telegram_sticker_format" not in columns:
                await conn.execute(text("ALTER TABLE gift_items ADD COLUMN telegram_sticker_format VARCHAR(16) NOT NULL DEFAULT 'static'"))
            request_columns = await conn.run_sync(lambda sync_conn: [c["name"] for c in inspect(sync_conn).get_columns("gift_requests")])
            if "charged_stars" not in request_columns:
                await conn.execute(text("ALTER TABLE gift_requests ADD COLUMN charged_stars INTEGER NOT NULL DEFAULT 0"))
    else:
        log.error("Production database is not configured; database initialization and bot startup are disabled")
    if ALLOW_EPHEMERAL_DB and not os.getenv("DATABASE_URL"):
        log.warning("TEMPORARY MODE: using ephemeral SQLite storage; data may be lost on redeploy or restart")
    if BOT_TOKEN and DATA_READY:
        bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        await sync_telegram_gifts_to_catalog()
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonDefault())
            log.info("Telegram Mini App disabled; default Telegram menu restored")
        except Exception:
            log.exception("Could not configure Telegram Mini App menu button")
        webhook_url = WEBHOOK_BASE_URL + "/telegram/webhook"
        try:
            await bot.set_webhook(
                url=webhook_url,
                secret_token=WEBHOOK_SECRET,
                allowed_updates=dp.resolve_used_update_types(),
                drop_pending_updates=False,
            )
            WEBHOOK_ACTIVE = True
            log.info("Telegram webhook configured: %s", webhook_url)
        except Exception:
            log.exception("Could not configure Telegram webhook")
            await bot.session.close()
            bot = None
            WEBHOOK_ACTIVE = False
            raise
    else:
        log.warning("BOT_TOKEN or database readiness is missing; Telegram bot is disabled")
    yield
    if bot:
        await bot.session.close()


app = FastAPI(title="VECTOR GIFTS", lifespan=lifespan)


@app.post("/telegram/webhook")
async def telegram_webhook(
    request: FastAPIRequest,
    x_telegram_bot_api_secret_token: str = Header(default="", alias="X-Telegram-Bot-Api-Secret-Token"),
):
    if not bot:
        raise HTTPException(status_code=503, detail="Telegram bot is not ready.")
    if not hmac.compare_digest(x_telegram_bot_api_secret_token, WEBHOOK_SECRET):
        raise HTTPException(status_code=403, detail="Invalid webhook secret.")
    try:
        update_data = await request.json()
        update = Update.model_validate(update_data, context={"bot": bot})
    except Exception:
        log.exception("Invalid Telegram webhook payload")
        raise HTTPException(status_code=400, detail="Invalid Telegram update.")
    try:
        await dp.feed_update(bot, update)
    except Exception:
        log.exception("Telegram webhook handler failed")
        raise HTTPException(status_code=500, detail="Telegram update processing failed.")
    return {"ok": True}


@app.get("/miniapp")
async def miniapp_disabled():
    return RedirectResponse(url=f"https://t.me/{BOT_USERNAME}", status_code=307)

@app.head("/miniapp")
async def miniapp_head_disabled():
    return Response(status_code=307, headers={"Location": f"https://t.me/{BOT_USERNAME}"})


@app.get("/api/telegram-gifts/{gift_id}/image")
async def telegram_gift_image(gift_id: str):
    if not bot:
        raise HTTPException(status_code=503, detail="Telegram bot is not ready.")
    async with Session() as session:
        item = await session.scalar(select(GiftItem).where(GiftItem.telegram_gift_id == gift_id))
        file_id = item.telegram_sticker_file_id if item else ""
        sticker_format = item.telegram_sticker_format if item else "static"
    if not file_id:
        raise HTTPException(status_code=404, detail="Gift sticker not found.")
    try:
        file = await bot.get_file(file_id)
        path = (file.file_path or "").lower()
        buffer = io.BytesIO()
        await bot.download(file_id, destination=buffer)
        data = buffer.getvalue()
        if not data:
            raise RuntimeError("Empty Telegram sticker file")
        headers = {"Cache-Control": "public, max-age=3600", "X-Content-Type-Options": "nosniff"}
        # Telegram may return TGS as gzip or already-unpacked JSON; detect by file path and magic bytes.
        if path.endswith(".tgs") or (sticker_format == "animated" and not path.endswith((".webp", ".png", ".jpg", ".jpeg"))):
            if data[:2] == b"\x1f\\x8b":
                data = gzip.decompress(data)
            return Response(content=data, media_type="application/json", headers=headers)
        if path.endswith(".webm") or sticker_format == "video":
            return Response(content=data, media_type="video/webm", headers={**headers, "Accept-Ranges": "bytes"})
        if path.endswith(".png") or data.startswith(b"\x89PNG\\r\\n\\x1a\\n"):
            mime = "image/png"
        elif path.endswith((".jpg", ".jpeg")) or data.startswith(b"\xff\\xd8\\xff"):
            mime = "image/jpeg"
        else:
            mime = "image/webp"
        return Response(content=data, media_type=mime, headers=headers)
    except Exception:
        log.exception("Could not load Telegram gift sticker %s", gift_id)
        raise HTTPException(status_code=502, detail="Could not load Telegram gift sticker.")


@app.get("/api/miniapp/me")
async def miniapp_me(tg_user: dict = Depends(miniapp_user)):
    await save_user(SimpleNamespace(id=tg_user["id"], username=tg_user.get("username"),
                                    first_name=tg_user.get("first_name", "")))
    return {"id":tg_user["id"],"first_name":tg_user.get("first_name",""),
            "photo_url":tg_user.get("photo_url", ""),
            "is_owner":bool(OWNER_ID and tg_user["id"] == OWNER_ID)}


@app.post("/api/miniapp/sponsors/check")
async def miniapp_check_sponsors(tg_user: dict = Depends(miniapp_user)):
    user_id = tg_user["id"]
    if not await check_required_subscriptions(user_id):
        raise HTTPException(status_code=403, detail="Обязательные подписки на каналы сейчас отключены.")
    if not PIARFLOW_ENABLED or not PIARFLOW_API_KEY:
        return {"completed": True, "remaining": []}
    try:
        completed, remaining = await piarflow_check_pending(user_id)
        if not PIARFLOW_PENDING.get(user_id):
            remaining = await piarflow_get_pending(user_id, user_id)
            completed = not bool(remaining)
        return {"completed": completed, "remaining": remaining}
    except Exception as exc:
        log.warning("PiarFlow Mini App check failed: %s", exc)
        raise HTTPException(status_code=503, detail="PiarFlow временно недоступен. Попробуй позже.")


@app.post("/api/miniapp/case")
async def miniapp_open_case(tg_user: dict = Depends(miniapp_user)):
    user_id = tg_user["id"]
    await save_user(SimpleNamespace(id=user_id, username=tg_user.get("username"),
                                    first_name=tg_user.get("first_name", "")))
    if not await check_required_subscriptions(user_id):
        raise HTTPException(status_code=403, detail="Обязательные подписки на каналы сейчас отключены.")
    if PIARFLOW_ENABLED and PIARFLOW_API_KEY:
        try:
            links = await piarflow_get_pending(user_id, user_id)
        except Exception as exc:
            log.warning("PiarFlow Mini App fetch failed: %s", exc)
            raise HTTPException(status_code=503, detail="Не удалось загрузить задания спонсоров. Попробуй позже.")
        if links:
            return {"needs_sponsors": True, "sponsors": links}
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        async with Session() as session:
            profile = await session.get(CaseProfile, user_id)
            if profile is None:
                profile = CaseProfile(telegram_id=user_id, points=0, last_case_day="")
                session.add(profile)
            if profile.last_case_day == today:
                raise HTTPException(status_code=409, detail="Ты уже открывал бесплатный кейс сегодня. Возвращайся завтра.")
            session.add(CaseDailyClaim(telegram_id=user_id, day_key=today))
            await session.flush()
            roll = __import__("random").random() * 100
            if roll < 79:
                prize, points = "Ничего", 0
            elif roll < 98:
                prize, points = "+1 звезда", 1
            elif roll < 99:
                prize, points = "+5 звёзд", 5
            elif roll < 99.333333:
                prize, points = "Коллекционная карточка «Мишка»", 0
            elif roll < 99.666666:
                prize, points = "Коллекционная карточка «Ракета»", 0
            else:
                prize, points = "Коллекционная карточка «Алмаз»", 0
            profile.last_case_day = today
            profile.points += points
            session.add(CaseHistory(telegram_id=user_id, prize=prize, points_delta=points))
            await session.commit()
            total = profile.points
    except IntegrityError:
        raise HTTPException(status_code=409, detail="Ты уже открывал бесплатный кейс сегодня. Возвращайся завтра.")
    return {"prize": prize, "points": points, "total": total}


@app.get("/api/miniapp/engagement")
async def miniapp_engagement(tg_user: dict = Depends(miniapp_user)):
    user_id = tg_user["id"]
    async with Session() as session:
        profile = await session.get(CaseProfile, user_id)
        points = profile.points if profile else 0
        invited = await session.scalar(select(func.count(ReferralAttribution.referred_id)).where(ReferralAttribution.referrer_id == user_id)) or 0
        case_days = await session.scalar(select(func.count(CaseDailyClaim.id)).where(CaseDailyClaim.telegram_id == user_id)) or 0
        delivered = await session.scalar(select(func.count(GiftRequest.id)).where(GiftRequest.telegram_id == user_id, GiftRequest.status == "delivered")) or 0
        leaders = (await session.execute(select(User.first_name, CaseProfile.points).join(CaseProfile, CaseProfile.telegram_id == User.telegram_id).order_by(CaseProfile.points.desc(), User.telegram_id.asc()).limit(5))).all()
    achievements = [
        {"icon":"🌱","title":"Первый шаг","description":"Профиль VECTOR создан","done":True,"progress":100},
        {"icon":"🎁","title":"Коллекционер","description":f"Ежедневные кейсы: {min(case_days, 3)}/3","done":case_days >= 3,"progress":min(100, case_days * 100 // 3)},
        {"icon":"🔥","title":"Активный участник","description":f"Ежедневные кейсы: {min(case_days, 7)}/7","done":case_days >= 7,"progress":min(100, case_days * 100 // 7)},
        {"icon":"👥","title":"Команда","description":f"Приглашено друзей: {min(invited, 3)}/3","done":invited >= 3,"progress":min(100, invited * 100 // 3)},
        {"icon":"💎","title":"Первый обмен","description":f"Получено подарков: {min(delivered, 1)}/1","done":delivered >= 1,"progress":100 if delivered else 0},
        {"icon":"🏆","title":"Опытный","description":f"Получено подарков: {min(delivered, 5)}/5","done":delivered >= 5,"progress":min(100, delivered * 100 // 5)},
    ]
    username = BOT_USERNAME
    return {"points": points, "invited": invited, "case_days": case_days, "delivered": delivered,
            "achievements": achievements,
            "tasks": [
                {"icon":"🎁","title":"Забрать ежедневный кейс","description":f"Открыто кейсов: {case_days}","done":case_days > 0,"progress":100 if case_days else 0},
                {"icon":"👥","title":"Позвать друга","description":f"Приглашено друзей: {min(invited, 1)}/1","done":invited >= 1,"progress":min(100, invited * 100)},
                {"icon":"💎","title":"Получить первый подарок","description":f"Выдано подарков: {delivered}/1","done":delivered >= 1,"progress":100 if delivered else 0},
            ],
            "leaderboard": [{"name": (name or "Участник")[:24], "points": value or 0} for name, value in leaders],
            "referral_link": f"https://t.me/{escape(username)}?start=ref_{user_id}"}


@app.get("/api/miniapp/catalog")
async def miniapp_catalog(_: dict = Depends(miniapp_user)):
    async with Session() as session:
        items = (await session.scalars(select(GiftItem).where(GiftItem.active.is_(True),GiftItem.stock>0).order_by(GiftItem.id))).all()
    return {"items":[{"id":g.id,"title":g.title,"description":g.description,"price_stars":g.price_stars,
                      "stock":g.stock,"image_url":g.image_url,"telegram_sticker_format":g.telegram_sticker_format} for g in items]}


@app.post("/api/miniapp/request")
async def miniapp_request(payload: MiniAppRequestPayload, tg_user: dict = Depends(miniapp_user)):
    user_id = tg_user["id"]
    await save_user(SimpleNamespace(id=user_id, username=tg_user.get("username"), first_name=tg_user.get("first_name", "")))
    async with Session() as session:
        try:
            async with session.begin():
                item = await session.scalar(select(GiftItem).where(GiftItem.id == payload.gift_id).with_for_update())
                if not item or not item.active or item.stock <= 0:
                    raise HTTPException(status_code=409, detail="Подарок сейчас недоступен.")
                profile = await session.scalar(select(CaseProfile).where(CaseProfile.telegram_id == user_id).with_for_update())
                balance = profile.points if profile else 0
                if balance < item.price_stars:
                    raise HTTPException(status_code=409, detail=f"Недостаточно звёзд. Нужно: {item.price_stars} ⭐, у тебя: {balance} ⭐.")
                existing = await session.scalar(select(GiftRequest).where(
                    GiftRequest.telegram_id == user_id, GiftRequest.gift_id == item.id
                ).with_for_update())
                if existing and existing.status != "rejected":
                    raise HTTPException(status_code=409, detail="У тебя уже есть заявка на этот подарок.")
                if profile is None:
                    raise HTTPException(status_code=409, detail="На балансе недостаточно звёзд.")
                profile.points -= item.price_stars
                session.add(CaseHistory(telegram_id=user_id, prize=f"Обмен: {item.title}", points_delta=-item.price_stars))
                if existing:
                    existing.status = "pending"
                    existing.charged_stars = item.price_stars
                    existing.created_at = datetime.now(timezone.utc)
                    request_id = existing.id
                else:
                    req = GiftRequest(telegram_id=user_id, gift_id=item.id, status="pending", charged_stars=item.price_stars)
                    session.add(req)
                    await session.flush()
                    request_id = req.id
                new_balance = profile.points
        except IntegrityError:
            raise HTTPException(status_code=409, detail="Заявка уже существует. Проверь историю обменов.")
    if bot:
        try:
            await bot.send_message(OWNER_ID, f"🎁 <b>Новая заявка на обмен</b>\nЗаявка #{request_id}\nПользователь: <code>{user_id}</code>\nПодарок: {escape(item.title)}\nСписано: ⭐ {item.price_stars}")
        except Exception:
            log.warning("Could not notify owner about exchange request %s", request_id)
    return {"ok": True, "request_id": request_id, "balance": new_balance, "charged": item.price_stars}



@app.get("/api/miniapp/orders")
async def miniapp_orders(tg_user: dict = Depends(miniapp_user)):
    async with Session() as session:
        rows = (await session.execute(
            select(GiftRequest, GiftItem).join(GiftItem, GiftItem.id == GiftRequest.gift_id)
            .where(GiftRequest.telegram_id == tg_user["id"])
            .order_by(GiftRequest.created_at.desc()).limit(50)
        )).all()
    labels = {"pending": "На рассмотрении", "approved": "Одобрена", "rejected": "Отклонена", "delivered": "Выдана"}
    return {"requests": [{"id": req.id, "title": gift.title, "status": req.status,
                          "status_label": labels.get(req.status, req.status)} for req, gift in rows]}

@app.get("/api/miniapp/admin/stats")
async def miniapp_admin_stats(tg_user: dict = Depends(miniapp_user)):
    require_miniapp_owner(tg_user)
    async with Session() as session:
        users = await session.scalar(select(func.count(User.telegram_id))) or 0
        gifts = await session.scalar(select(func.count(GiftItem.id))) or 0
        requests = await session.scalar(select(func.count(GiftRequest.id))) or 0
        pending = await session.scalar(select(func.count(GiftRequest.id)).where(GiftRequest.status == "pending")) or 0
        referrals = await session.scalar(select(func.count(ReferralAttribution.referred_id))) or 0
        case_opens = await session.scalar(select(func.count(CaseHistory.id))) or 0
        case_users = await session.scalar(select(func.count(func.distinct(CaseHistory.telegram_id)))) or 0
        points = await session.scalar(select(func.coalesce(func.sum(CaseProfile.points), 0))) or 0
    return {"users": users, "gifts": gifts, "requests": requests, "pending": pending,
            "referrals": referrals, "case_opens": case_opens, "case_users": case_users,
            "virtual_points": points}


@app.get("/api/miniapp/admin")
async def miniapp_admin(tg_user: dict = Depends(miniapp_user)):
    require_miniapp_owner(tg_user)
    async with Session() as session:
        gifts=(await session.scalars(select(GiftItem).order_by(GiftItem.id.desc()))).all()
        requests=(await session.execute(select(GiftRequest,GiftItem).join(GiftItem,GiftItem.id==GiftRequest.gift_id).order_by(GiftRequest.created_at.desc()).limit(100))).all()
    return {"gifts":[{"id":g.id,"title":g.title,"description":g.description,"price_stars":g.price_stars,"stock":g.stock,"image_url":g.image_url,"active":g.active} for g in gifts],
            "requests":[{"id":r.id,"telegram_id":r.telegram_id,"title":g.title,"status":r.status} for r,g in requests]}


@app.post("/api/miniapp/admin/gifts")
async def miniapp_admin_save_gift(payload: MiniAppGiftPayload,tg_user: dict = Depends(miniapp_user)):
    require_miniapp_owner(tg_user)
    title=payload.title.strip(); image_url=payload.image_url.strip()
    if not title or len(title)>120 or len(payload.description)>500 or len(image_url)>1000 or payload.price_stars<1 or payload.stock<0 or payload.stock>10000:
        raise HTTPException(status_code=400,detail="Проверь поля товара.")
    if image_url and not image_url.startswith(("https://","http://")):
        raise HTTPException(status_code=400,detail="Некорректная ссылка изображения.")
    async with Session() as session:
        if payload.id:
            gift=await session.get(GiftItem,payload.id)
            if not gift: raise HTTPException(status_code=404,detail="Товар не найден.")
            gift.title=title;gift.description=payload.description.strip();gift.price_stars=payload.price_stars
            gift.stock=payload.stock;gift.image_url=image_url;gift.active=payload.active
        else:
            session.add(GiftItem(title=title,description=payload.description.strip(),price_stars=payload.price_stars,stock=payload.stock,image_url=image_url,active=payload.active))
        await session.commit()
    return {"ok":True}


@app.post("/api/miniapp/admin/requests/{request_id}")
async def miniapp_admin_update_request(request_id:int,payload:MiniAppStatusPayload,tg_user:dict=Depends(miniapp_user)):
    require_miniapp_owner(tg_user)
    if payload.status not in {"approved","rejected","delivered"}:
        raise HTTPException(status_code=400,detail="Недопустимый статус.")
    await update_request(request_id,payload.status)
    return {"ok":True}





@app.get("/health")
async def health():
    return {"ok": True, "service": "vector-gifts", "bot_running": bool(bot),
            "webhook_active": WEBHOOK_ACTIVE, "data_ready": DATA_READY}


@app.get("/", response_class=HTMLResponse)
async def landing():
    link = f"https://t.me/{escape(BOT_USERNAME)}"
    return HTMLResponse(f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>VECTOR GIFTS</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#08090b;color:#f2f3f4;font-family:Inter,Arial,sans-serif}}main{{max-width:1180px;margin:auto;padding:28px}}header{{display:flex;justify-content:space-between;align-items:center;margin:10px 0 30px;padding-bottom:22px;border-bottom:1px solid #292c30}}.brand{{font-weight:900;letter-spacing:.24em;font-size:14px}}.muted{{color:#9298a0;font-size:13px}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:13px}}.card{{background:linear-gradient(145deg,#17191c,#101113);border:1px solid #2d3034;border-radius:18px;padding:22px;margin-bottom:16px;box-shadow:0 12px 35px #0002}}.num{{font-size:34px;font-weight:800;margin-top:9px;letter-spacing:-.04em}}h2{{font-size:16px;letter-spacing:.01em;margin:0 0 18px}}table{{width:100%;border-collapse:collapse;font-size:14px;min-width:560px}}th,td{{padding:13px 10px;text-align:left;border-bottom:1px solid #292c30;vertical-align:middle}}th{{color:#a1a6ad;font-size:11px;text-transform:uppercase;letter-spacing:.1em}}td{{color:#e0e2e5}}tr:last-child td{{border-bottom:0}}input,textarea{{padding:13px 14px;background:#0c0e10;color:#f5f5f5;border:1px solid #383c42;border-radius:10px;width:100%;margin:8px 0 15px;font:inherit;outline:none}}input:focus,textarea:focus{{border-color:#aeb4bd;box-shadow:0 0 0 3px #ffffff10}}label{{color:#b8bdc4;font-size:13px}}button{{background:#e5e7e9;color:#111316;border:0;border-radius:9px;padding:10px 14px;cursor:pointer;margin:2px;font-weight:700;transition:.18s}}button:hover{{background:#fff;transform:translateY(-1px)}}button.light{{background:#292d32;color:#e4e6e9}}button.light:hover{{background:#3a3f46}}.scroll{{overflow:auto;border:1px solid #292c30;border-radius:12px}}.card .muted{{letter-spacing:.03em}}.card>form{{max-width:650px}}.card>form button{{margin-top:2px}}p.muted{{padding:10px 2px 25px;line-height:1.7}}@media(max-width:600px){{main{{padding:17px}}header{{gap:14px}}.card{{padding:17px}}}}
</style></head><body><main class="wrap"><nav><div class="logo">VECTOR</div><a class="pill" href="{link}">Telegram 💎</a></nav><section class="hero"><div class="eyebrow">VECTOR / GIFTS</div><h1>Gifts.<br>Made special.</h1><p>Автоматическая выдача Telegram Gifts победителям публичных розыгрышей.</p><a class="cta" href="{link}">Открыть Telegram 💎</a></section><section class="grid"><article class="tile"><span>🎁</span><b>Gift Catalog</b><p>Просмотр доступных позиций и бесплатная заявка.</p></article><article class="tile"><span>📦</span><b>My Requests</b><p>Статус каждой заявки в Telegram.</p></article><article class="tile"><span>💎</span><b>Admin Review</b><p>Ручная проверка наличия и подтверждение.</p></article></section><footer>VECTOR GIFTS · No paid openings, wagers, or random prize draws.</footer></main></body></html>""")


@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(_: str = Depends(require_admin)):
    if not DATA_READY:
        raise HTTPException(status_code=503, detail="Configure a persistent DATABASE_URL before using the admin panel.")
    async with Session() as session:
        users = await session.scalar(select(func.count(User.telegram_id))) or 0
        gifts = (await session.scalars(select(GiftItem).order_by(GiftItem.id.desc()))).all()
        requests = (await session.execute(
            select(GiftRequest, GiftItem, User).join(GiftItem, GiftItem.id == GiftRequest.gift_id)
            .join(User, User.telegram_id == GiftRequest.telegram_id)
            .order_by(GiftRequest.created_at.desc()).limit(100)
        )).all()
        pending = await session.scalar(select(func.count(GiftRequest.id)).where(GiftRequest.status == "pending")) or 0
    token = csrf_token()
    gift_rows = "".join(f"""<tr><td><form method='post' action='/admin/gifts/{g.id}/edit'><input type='hidden' name='csrf' value='{token}'><b>#{g.id}</b><label>Название</label><input name='title' maxlength='120' value='{escape(g.title, quote=True)}' required><label>Описание</label><textarea name='description' maxlength='500'>{escape(g.description, quote=True)}</textarea><label>Цена (Stars)</label><input name='price_stars' type='number' min='1' max='1000000' value='{g.price_stars}' required><label>Остаток</label><input name='stock' type='number' min='0' max='10000' value='{g.stock}' required><label>URL картинки</label><input name='image_url' maxlength='1000' value='{escape(g.image_url, quote=True)}'><label><input name='active' type='checkbox' value='true' {'checked' if g.active else ''}> Показывать в каталоге</label><button>Сохранить</button></form></td></tr>""" for g in gifts) or "<tr><td>Каталог пуст</td></tr>"
    request_rows = ""
    for req, gift, user in requests:
        action = ""
        if req.status == "pending":
            action = f"<form method='post' action='/admin/request/{req.id}/approve'><input type='hidden' name='csrf' value='{token}'><button>Одобрить</button></form><form method='post' action='/admin/request/{req.id}/reject'><input type='hidden' name='csrf' value='{token}'><button class='light'>Отклонить</button></form>"
        elif req.status == "approved":
            action = f"<form method='post' action='/admin/request/{req.id}/delivered'><input type='hidden' name='csrf' value='{token}'><button>Подтвердить выдачу</button></form>"
        request_rows += f"<tr><td>{req.id}</td><td>{req.telegram_id} · {escape(user.first_name or '')} @{escape(user.username or '—')}</td><td>{escape(gift.title)}</td><td>{escape(req.status)}</td><td>{action}</td></tr>"
    if not request_rows:
        request_rows = "<tr><td colspan='5'>Заявок пока нет</td></tr>"
    html = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>VECTOR Admin</title><style>    *{{box-sizing:border-box}}body{{margin:0;background:#f5f5f6;color:#171719;font-family:Inter,Arial,sans-serif}}main{{max-width:1100px;margin:auto;padding:28px}}header{{display:flex;justify-content:space-between;margin:10px 0 28px}}.brand{{font-weight:900;letter-spacing:.2em}}.muted{{color:#888;font-size:13px}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}}.card{{background:white;border:1px solid #e5e5e7;border-radius:16px;padding:20px;margin-bottom:16px}}.num{{font-size:32px;font-weight:800;margin-top:8px}}h2{{font-size:17px}}table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{padding:11px 8px;text-align:left;border-bottom:1px solid #eee;vertical-align:top}}th{{color:#888}}input,textarea{{padding:12px;border:1px solid #ddd;border-radius:9px;width:100%;margin:7px 0 14px}}button{{background:#171719;color:#fff;border:0;border-radius:9px;padding:10px 13px;cursor:pointer;margin:2px}}button.light{{background:#eee;color:#222}}.scroll{{overflow:auto}}form.inline{{display:inline}}


</style></head><body><main><header><div class="brand">VECTOR / ADMIN</div><div class="muted">Protected dashboard</div></header><section class="stats"><div class="card"><div class="muted">Пользователи</div><div class="num">{users}</div></div><div class="card"><div class="muted">Заявки на рассмотрении</div><div class="num">{pending}</div></div><div class="card"><div class="muted">Позиций в каталоге</div><div class="num">{len(gifts)}</div></div></section><section class="card"><h2>Добавить позицию в каталог</h2><form method="post" action="/admin/gifts"><input type="hidden" name="csrf" value="{token}"><label>Название</label><input name="title" maxlength="120" required><label>Описание</label><textarea name="description" maxlength="500"></textarea><label>Цена (Stars)</label><input name="price_stars" type="number" min="1" max="1000000" value="13" required><label>Количество доступных единиц</label><input name="stock" type="number" min="0" max="10000" value="0" required><label>URL картинки</label><input name="image_url" maxlength="1000" placeholder="https://..."><button>Добавить позицию</button></form></section><section class="card"><h2>Каталог</h2><div class="scroll"><table><thead><tr><th>Редактирование товара</th></tr></thead><tbody>{gift_rows}</tbody></table></div></section><section class="card"><h2>Заявки</h2><div class="scroll"><table><thead><tr><th>ID</th><th>Участник</th><th>Позиция</th><th>Статус</th><th>Действие</th></tr></thead><tbody>{request_rows}</tbody></table></div></section><p class="muted">Заявки обрабатываются вручную в порядке поступления. Никаких случайных выборов или платежей.</p></main></body></html>"""
    return HTMLResponse(html)


@app.post("/admin/gifts")
async def add_gift(title: str = Form(...), description: str = Form(""), stock: int = Form(...),
                   price_stars: int = Form(13), image_url: str = Form(""),
                   csrf: str = Form(...), _: str = Depends(require_admin)):
    if not csrf_valid(csrf):
        raise HTTPException(status_code=403, detail="Form expired. Reload the admin page.")
    if not DATA_READY:
        raise HTTPException(status_code=503, detail="Configure a persistent DATABASE_URL first.")
    title = title.strip()
    if not title or len(title) > 120 or stock < 0 or stock > 10000 or price_stars < 1 or price_stars > 1000000 or len(image_url) > 1000:
        raise HTTPException(status_code=400, detail="Invalid gift details")
    async with Session() as session:
        session.add(GiftItem(title=title, description=description.strip()[:500], stock=stock, price_stars=price_stars, image_url=image_url.strip(), active=True))
        await session.commit()
    return RedirectResponse("/admin", status_code=303)


async def update_request(request_id: int, new_status: str):
    user_id = None
    gift_title = ""
    refunded = 0
    async with Session() as session:
        async with session.begin():
            req = await session.scalar(select(GiftRequest).where(GiftRequest.id == request_id).with_for_update())
            if not req:
                raise HTTPException(status_code=404, detail="Заявка не найдена.")
            user_id = req.telegram_id
            gift = await session.scalar(select(GiftItem).where(GiftItem.id == req.gift_id).with_for_update())
            gift_title = gift.title if gift else "Подарок"
            if new_status == "approved":
                if req.status != "pending":
                    raise HTTPException(status_code=409, detail="Заявка уже обработана.")
                if not gift or not gift.active or gift.stock <= 0:
                    raise HTTPException(status_code=409, detail="Подарок закончился.")
                gift.stock -= 1
            elif new_status == "delivered":
                if req.status != "approved":
                    raise HTTPException(status_code=409, detail="Сначала одобри заявку.")
            elif new_status == "rejected":
                if req.status != "pending":
                    raise HTTPException(status_code=409, detail="Можно отклонить только ожидающую заявку.")
                profile = await session.scalar(select(CaseProfile).where(CaseProfile.telegram_id == req.telegram_id).with_for_update())
                if profile is None:
                    profile = CaseProfile(telegram_id=req.telegram_id, points=0)
                    session.add(profile)
                price = req.charged_stars or 0
                profile.points += price
                refunded = price
                if price:
                    session.add(CaseHistory(telegram_id=req.telegram_id, prize=f"Возврат за отклонённую заявку: {gift_title}", points_delta=price))
            req.status = new_status
    if bot and user_id:
        messages = {
            "approved": f"✅ Заявка #{request_id} одобрена. Подарок «{gift_title}» готовится к выдаче.",
            "rejected": f"↩️ Заявка #{request_id} отклонена. Возвращено ⭐ {refunded} на баланс.",
            "delivered": f"✨ Подарок «{gift_title}» по заявке #{request_id} отмечен как выданный!"
        }
        try:
            await bot.send_message(user_id, messages[new_status])
        except Exception:
            log.warning("Could not notify user %s about request %s", user_id, request_id)



@app.post("/admin/gifts/{gift_id}/edit")
async def edit_gift(gift_id: int, title: str = Form(...), description: str = Form(""),
                    price_stars: int = Form(...), stock: int = Form(...), image_url: str = Form(""),
                    active: str = Form(""), csrf: str = Form(...), _: str = Depends(require_admin)):
    if not csrf_valid(csrf):
        raise HTTPException(status_code=403, detail="Form expired. Reload the admin page.")
    title = title.strip()
    image_url = image_url.strip()
    if not title or len(title) > 120 or len(description) > 500 or len(image_url) > 1000:
        raise HTTPException(status_code=400, detail="Invalid text fields")
    if price_stars < 1 or price_stars > 1000000 or stock < 0 or stock > 10000:
        raise HTTPException(status_code=400, detail="Invalid price or stock")
    if image_url and not image_url.startswith(("https://", "http://")):
        raise HTTPException(status_code=400, detail="Image URL must start with http:// or https://")
    async with Session() as session:
        gift = await session.get(GiftItem, gift_id)
        if not gift:
            raise HTTPException(status_code=404, detail="Gift not found")
        gift.title = title
        gift.description = description.strip()
        gift.price_stars = price_stars
        gift.stock = stock
        gift.image_url = image_url
        gift.active = active.lower() == "true"
        await session.commit()
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/request/{request_id}/approve")
async def approve_request(request_id: int, csrf: str = Form(...), _: str = Depends(require_admin)):
    if not csrf_valid(csrf):
        raise HTTPException(status_code=403, detail="Form expired. Reload the admin page.")
    await update_request(request_id, "approved")
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/request/{request_id}/reject")
async def reject_request(request_id: int, csrf: str = Form(...), _: str = Depends(require_admin)):
    if not csrf_valid(csrf):
        raise HTTPException(status_code=403, detail="Form expired. Reload the admin page.")
    await update_request(request_id, "rejected")
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/request/{request_id}/delivered")
async def delivered_request(request_id: int, csrf: str = Form(...), _: str = Depends(require_admin)):
    if not csrf_valid(csrf):
        raise HTTPException(status_code=403, detail="Form expired. Reload the admin page.")
    await update_request(request_id, "delivered")
    return RedirectResponse("/admin", status_code=303)