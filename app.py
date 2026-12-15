import asyncio
import hashlib
import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from html import escape

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message, ReplyKeyboardMarkup
from fastapi import Depends, FastAPI, Form, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, UniqueConstraint, func, select, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("vector-gifts")

# Accept the legacy mixed-case key shown in the Render dashboard, while preferring the canonical name.
BOT_TOKEN = (os.getenv("BOT_TOKEN") or os.getenv("Bot_Token") or "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
BOT_USERNAME = os.getenv("BOT_USERNAME", "vctorw").lstrip("@")
APP_ENV = os.getenv("APP_ENV", "development")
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
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class GiftRequest(Base):
    __tablename__ = "gift_requests"
    __table_args__ = (UniqueConstraint("telegram_id", "gift_id", name="uq_user_gift_request"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    gift_id: Mapped[int] = mapped_column(ForeignKey("gift_items.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class DailyBoxClaim(Base):
    __tablename__ = "daily_box_claims"
    __table_args__ = (UniqueConstraint("telegram_id", "day_key", name="uq_daily_box_user_day"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    day_key: Mapped[str] = mapped_column(String(10), index=True)
    gift_id: Mapped[int] = mapped_column(ForeignKey("gift_items.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


router = Router()
bot: Bot | None = None
dp = Dispatcher()
dp.include_router(router)

TEXT = {
    "ru": {
        "welcome": "Добро пожаловать в <b>VECTOR GIFTS</b> — каталог подарков и коллекций.",
        "menu": "Выбери раздел:",
        "catalog": "🎁 <b>Каталог подарков</b>\nВыбери доступный подарок. Заявки бесплатные и обрабатываются администратором в порядке поступления.",
        "empty": "Сейчас каталог пуст. Загляни позже!",
        "my": "📦 <b>Мои заявки</b>\n{items}",
        "none": "У тебя пока нет заявок.",
        "profile": "👤 <b>Профиль</b>\nID: <code>{id}</code>\nЯзык: {lang}\nЗаявок: {count}",
        "about": "VECTOR GIFTS — каталог доступных подарков. Заявка бесплатная, не является покупкой и не гарантирует выдачу: администратор проверяет наличие и подтверждает запрос. Нет платных открытий, ставок или случайного выбора победителей.",
        "language": "Выбери язык / Choose language:",
        "set": "Язык обновлён.",
        "requested": "Заявка отправлена администратору. Статус можно посмотреть в «Мои заявки».",
        "duplicate": "Ты уже отправлял заявку на этот подарок.",
        "unavailable": "Подарок сейчас недоступен.",
        "not_ready": "Сервис настраивается. Отправка заявок пока отключена."
    },
    "en": {
        "welcome": "Welcome to <b>VECTOR GIFTS</b> — a gift and collection catalog.",
        "menu": "Choose a section:",
        "catalog": "🎁 <b>Gift catalog</b>\nChoose an available item. Requests are free and reviewed by an admin in the order received.",
        "empty": "The catalog is empty right now. Check back later!",
        "my": "📦 <b>My requests</b>\n{items}",
        "none": "You have no requests yet.",
        "profile": "👤 <b>Profile</b>\nID: <code>{id}</code>\nLanguage: {lang}\nRequests: {count}",
        "about": "VECTOR GIFTS is a catalog of available gifts. Requests are free, are not purchases, and do not guarantee fulfillment: an admin checks availability and approves each request. No paid openings, wagers, or random winner selection.",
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



def reply_main_keyboard(lang: str) -> ReplyKeyboardMarkup:
    labels = [
        ["🎁 Отправить подарок" if lang == "ru" else "🎁 Send a gift"],
        ["🎁 Получить подарок" if lang == "ru" else "🎁 Get a gift"],
        ["🎁 Ежедневный подарок" if lang == "ru" else "🎁 Daily Gift"],
        ["🎮 Игры" if lang == "ru" else "🎮 Games"],
        ["⭐ Заработать звёзды" if lang == "ru" else "⭐ Earn Stars"],
        ["👤 Профиль / Баланс" if lang == "ru" else "👤 Profile / Balance"],
        ["📣 Наш канал с розыгрышами" if lang == "ru" else "📣 Our channel"],
        ["🌐 Язык / Language"],
        ["🆘 Помощь" if lang == "ru" else "🆘 Help"],
    ]
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label)] for row in labels for label in row],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Выбери раздел" if lang == "ru" else "Choose a section",
    )


def main_keyboard(lang: str) -> InlineKeyboardMarkup:
    labels = [
        ("🎁 Каталог" if lang == "ru" else "🎁 Catalog", "catalog"),
        ("📦 Мои заявки" if lang == "ru" else "📦 My requests", "my"),
        ("👤 Профиль" if lang == "ru" else "👤 Profile", "profile"),
        ("ℹ️ О проекте" if lang == "ru" else "ℹ️ About", "about"),
        ("🌐 Язык" if lang == "ru" else "🌐 Language", "language")
    ]
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=a, callback_data=b)] for a, b in labels])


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


@router.message(CommandStart())
async def start(message: Message):
    user = await save_user(message.from_user)
    await message.answer(tr(user.language, "welcome"), reply_markup=reply_main_keyboard(user.language))


@router.message(F.text)
async def reply_menu_router(message: Message):
    if not message.from_user or not message.text:
        return
    text_value = message.text.strip()
    user = await save_user(message.from_user)
    ru = user.language == "ru"

    catalog_labels = {"🎁 Отправить подарок", "🎁 Получить подарок", "🎁 Send a gift", "🎁 Get a gift"}
    profile_labels = {"👤 Профиль / Баланс", "👤 Profile / Balance"}
    language_labels = {"🌐 Язык / Language"}
    help_labels = {"🆘 Помощь", "🆘 Help"}
    daily_labels = {"🎁 Ежедневный бокс", "🎁 Daily Box"}
    game_labels = {"🎮 Игры", "🎮 Games"}
    stars_labels = {"⭐ Заработать звёзды", "⭐ Earn Stars"}
    channel_labels = {"📣 Наш канал с розыгрышами", "📣 Our channel"}

    if text_value in catalog_labels:
        items = []
        if DATA_READY:
            async with Session() as session:
                items = (await session.scalars(
                    select(GiftItem).where(GiftItem.active.is_(True), GiftItem.stock > 0).order_by(GiftItem.id)
                )).all()
        if not items:
            await message.answer(tr(user.language, "empty"), reply_markup=reply_main_keyboard(user.language))
            return
        rows = [[InlineKeyboardButton(text=f"🎁 {item.title} · {item.price_stars} ⭐", callback_data=f"gift_{item.id}")] for item in items]
        await message.answer(tr(user.language, "catalog"), reply_markup=reply_main_keyboard(user.language))
        await message.answer("Выбери подарок:" if ru else "Choose a gift:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    elif text_value in profile_labels:
        async with Session() as session:
            count = await session.scalar(select(func.count(GiftRequest.id)).where(GiftRequest.telegram_id == user.telegram_id)) or 0
        lang = "Русский" if ru else "English"
        await message.answer(
            tr(user.language, "profile").format(id=user.telegram_id, lang=lang, count=count),
            reply_markup=reply_main_keyboard(user.language)
        )
    elif text_value in language_labels:
        keyboard = ReplyKeyboardMarkup(
            keyboard=[[KeyboardButton(text="🇷🇺 Русский"), KeyboardButton(text="🇬🇧 English")],
                      [KeyboardButton(text="🌐 Язык / Language")]],
            resize_keyboard=True, is_persistent=True
        )
        await message.answer(tr(user.language, "language"), reply_markup=keyboard)
    elif text_value in {"🇷🇺 Русский", "🇬🇧 English"}:
        lang = "ru" if text_value == "🇷🇺 Русский" else "en"
        await save_user(message.from_user, lang)
        await message.answer(tr(lang, "set"), reply_markup=reply_main_keyboard(lang))
    elif text_value in help_labels:
        await message.answer(
            "Выбери раздел в меню снизу. Заявки на подарки бесплатные и проверяются администратором."
            if ru else "Choose a section from the menu below. Gift requests are free and reviewed by an admin.",
            reply_markup=reply_main_keyboard(user.language)
        )
    elif text_value in daily_labels:
        if not DATA_READY:
            await message.answer(tr(user.language, "not_ready"), reply_markup=reply_main_keyboard(user.language))
            return
        day_key = datetime.now(timezone.utc).date().isoformat()
        async with Session() as session:
            previous = await session.scalar(
                select(DailyBoxClaim).where(
                    DailyBoxClaim.telegram_id == user.telegram_id,
                    DailyBoxClaim.day_key == day_key
                )
            )
            if previous:
                item = await session.get(GiftItem, previous.gift_id)
                result = (
                    f"🎁 Сегодня твой бокс уже открыт: <b>{escape(item.title) if item else 'подарок'}</b>."
                    if ru else f"🎁 You already opened today's box: <b>{escape(item.title) if item else 'gift'}</b>."
                )
            else:
                items = (await session.scalars(
                    select(GiftItem).where(GiftItem.active.is_(True), GiftItem.stock > 0)
                )).all()
                if not items:
                    result = "🎁 В боксе пока нет подарков. Загляни позже." if ru else "🎁 The box is empty for now. Check back later."
                else:
                    item = items[0]
                    session.add(DailyBoxClaim(telegram_id=user.telegram_id, day_key=day_key, gift_id=item.id))
                    existing = await session.scalar(
                        select(GiftRequest).where(
                            GiftRequest.telegram_id == user.telegram_id,
                            GiftRequest.gift_id == item.id
                        )
                    )
                    if not existing:
                        session.add(GiftRequest(telegram_id=user.telegram_id, gift_id=item.id))
                    try:
                        await session.commit()
                        result = (
                            f"🎉 В ежедневном боксе: <b>{escape(item.title)}</b>! Заявка отправлена администратору."
                            if ru else f"🎉 Your daily gift is: <b>{escape(item.title)}</b>! A request was sent to the admin."
                        )
                    except IntegrityError:
                        await session.rollback()
                        result = "Не удалось открыть бокс. Попробуй ещё раз." if ru else "Could not open the box. Please try again."
        await message.answer(result, reply_markup=reply_main_keyboard(user.language))
    elif text_value in game_labels:
        await message.answer(
            "🎮 Раздел игр скоро появится." if ru else "🎮 Games are coming soon.",
            reply_markup=reply_main_keyboard(user.language)
        )
    elif text_value in stars_labels:
        await message.answer(
            "⭐ Этот раздел пока недоступен." if ru else "⭐ This section is not available yet.",
            reply_markup=reply_main_keyboard(user.language)
        )
    elif text_value in channel_labels:
        await message.answer(
            "📣 Ссылка на канал будет добавлена администратором."
            if ru else "The channel link will be added by the admin.",
            reply_markup=reply_main_keyboard(user.language)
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
    await callback.message.edit_text(tr(lang, "set"), reply_markup=main_keyboard(lang))
    await callback.answer()


@router.callback_query(F.data == "catalog")
async def catalog(callback: CallbackQuery):
    user = await save_user(callback.from_user)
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
    text = f"🎁 <b>{escape(item.title)}</b>\n{escape(item.description)}\n\nЦена: <b>{item.price_stars} ⭐</b>\nДоступно: {item.stock}" if user.language == "ru" else f"🎁 <b>{escape(item.title)}</b>\n{escape(item.description)}\n\nPrice: <b>{item.price_stars} ⭐</b>\nAvailable: {item.stock}"
    label = "Отправить бесплатную заявку" if user.language == "ru" else "Submit free request"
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
    async with Session() as session:
        item = await session.get(GiftItem, gift_id)
        if not item or not item.active or item.stock <= 0:
            await callback.answer(tr(user.language, "unavailable"), show_alert=True)
            return
        session.add(GiftRequest(telegram_id=user.telegram_id, gift_id=gift_id))
        try:
            await session.commit()
            result = tr(user.language, "requested")
        except IntegrityError:
            await session.rollback()
            result = tr(user.language, "duplicate")
    await callback.message.edit_text(result, reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "my")
async def my_requests(callback: CallbackQuery):
    user = await save_user(callback.from_user)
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
    async with Session() as session:
        count = await session.scalar(select(func.count(GiftRequest.id)).where(GiftRequest.telegram_id == user.telegram_id)) or 0
    lang = "Русский" if user.language == "ru" else "English"
    await callback.message.edit_text(tr(user.language, "profile").format(id=user.telegram_id, lang=lang, count=count),
                                     reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "about")
async def about(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.edit_text(tr(user.language, "about"), reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "menu")
async def menu(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.edit_text(tr(user.language, "menu"), reply_markup=main_keyboard(user.language))
    await callback.answer()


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


@asynccontextmanager
async def lifespan(app: FastAPI):
    global bot
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        columns = await conn.run_sync(lambda sync_conn: [c["name"] for c in inspect(sync_conn).get_columns("gift_items")])
        if "price_stars" not in columns:
            await conn.execute(text("ALTER TABLE gift_items ADD COLUMN price_stars INTEGER NOT NULL DEFAULT 13"))
        if "image_url" not in columns:
            await conn.execute(text("ALTER TABLE gift_items ADD COLUMN image_url VARCHAR(1000) NOT NULL DEFAULT ''"))
    polling_task = None
    if ALLOW_EPHEMERAL_DB and not os.getenv("DATABASE_URL"):
        log.warning("TEMPORARY MODE: using ephemeral SQLite storage; data may be lost on redeploy or restart")
    if BOT_TOKEN and DATA_READY:
        bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        polling_task = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
        log.info("Telegram polling started")
    else:
        log.warning("BOT_TOKEN or persistent DATABASE_URL is missing; Telegram bot polling is disabled")
    yield
    if polling_task:
        await dp.stop_polling()
        await polling_task
    if bot:
        await bot.session.close()
    await engine.dispose()


app = FastAPI(title="VECTOR GIFTS", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"ok": True, "service": "vector-gifts", "bot_running": bool(bot), "data_ready": DATA_READY}


@app.get("/", response_class=HTMLResponse)
async def landing():
    link = f"https://t.me/{escape(BOT_USERNAME)}"
    return HTMLResponse(f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>VECTOR GIFTS</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#08090b;color:#f2f3f4;font-family:Inter,Arial,sans-serif}}main{{max-width:1180px;margin:auto;padding:28px}}header{{display:flex;justify-content:space-between;align-items:center;margin:10px 0 30px;padding-bottom:22px;border-bottom:1px solid #292c30}}.brand{{font-weight:900;letter-spacing:.24em;font-size:14px}}.muted{{color:#9298a0;font-size:13px}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:13px}}.card{{background:linear-gradient(145deg,#17191c,#101113);border:1px solid #2d3034;border-radius:18px;padding:22px;margin-bottom:16px;box-shadow:0 12px 35px #0002}}.num{{font-size:34px;font-weight:800;margin-top:9px;letter-spacing:-.04em}}h2{{font-size:16px;letter-spacing:.01em;margin:0 0 18px}}table{{width:100%;border-collapse:collapse;font-size:14px;min-width:560px}}th,td{{padding:13px 10px;text-align:left;border-bottom:1px solid #292c30;vertical-align:middle}}th{{color:#a1a6ad;font-size:11px;text-transform:uppercase;letter-spacing:.1em}}td{{color:#e0e2e5}}tr:last-child td{{border-bottom:0}}input,textarea{{padding:13px 14px;background:#0c0e10;color:#f5f5f5;border:1px solid #383c42;border-radius:10px;width:100%;margin:8px 0 15px;font:inherit;outline:none}}input:focus,textarea:focus{{border-color:#aeb4bd;box-shadow:0 0 0 3px #ffffff10}}label{{color:#b8bdc4;font-size:13px}}button{{background:#e5e7e9;color:#111316;border:0;border-radius:9px;padding:10px 14px;cursor:pointer;margin:2px;font-weight:700;transition:.18s}}button:hover{{background:#fff;transform:translateY(-1px)}}button.light{{background:#292d32;color:#e4e6e9}}button.light:hover{{background:#3a3f46}}.scroll{{overflow:auto;border:1px solid #292c30;border-radius:12px}}.card .muted{{letter-spacing:.03em}}.card>form{{max-width:650px}}.card>form button{{margin-top:2px}}p.muted{{padding:10px 2px 25px;line-height:1.7}}@media(max-width:600px){{main{{padding:17px}}header{{gap:14px}}.card{{padding:17px}}}}
</style></head><body><main class="wrap"><nav><div class="logo">VECTOR</div><a class="pill" href="{link}">Telegram ↗</a></nav><section class="hero"><div class="eyebrow">VECTOR / GIFTS</div><h1>Gifts.<br>Made special.</h1><p>Каталог подарков и коллекций с бесплатными заявками и ручным подтверждением наличия. A clean gift catalog with free requests and manual stock approval.</p><a class="cta" href="{link}">Открыть Telegram ↗</a></section><section class="grid"><article class="tile"><span>🎁</span><b>Gift Catalog</b><p>Просмотр доступных позиций и бесплатная заявка.</p></article><article class="tile"><span>📦</span><b>My Requests</b><p>Статус каждой заявки в Telegram.</p></article><article class="tile"><span>🛡️</span><b>Admin Review</b><p>Ручная проверка наличия и подтверждение.</p></article></section><footer>VECTOR GIFTS · No paid openings, wagers, or random prize draws.</footer></main></body></html>""")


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
    html = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>VECTOR Admin</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#f5f5f6;color:#171719;font-family:Inter,Arial,sans-serif}}main{{max-width:1100px;margin:auto;padding:28px}}header{{display:flex;justify-content:space-between;margin:10px 0 28px}}.brand{{font-weight:900;letter-spacing:.2em}}.muted{{color:#888;font-size:13px}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}}.card{{background:white;border:1px solid #e5e5e7;border-radius:16px;padding:20px;margin-bottom:16px}}.num{{font-size:32px;font-weight:800;margin-top:8px}}h2{{font-size:17px}}table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{padding:11px 8px;text-align:left;border-bottom:1px solid #eee;vertical-align:top}}th{{color:#888}}input,textarea{{padding:12px;border:1px solid #ddd;border-radius:9px;width:100%;margin:7px 0 14px}}button{{background:#171719;color:#fff;border:0;border-radius:9px;padding:10px 13px;cursor:pointer;margin:2px}}button.light{{background:#eee;color:#222}}.scroll{{overflow:auto}}form.inline{{display:inline}}</style></head><body><main><header><div class="brand">VECTOR / ADMIN</div><div class="muted">Protected dashboard</div></header><section class="stats"><div class="card"><div class="muted">Пользователи</div><div class="num">{users}</div></div><div class="card"><div class="muted">Заявки на рассмотрении</div><div class="num">{pending}</div></div><div class="card"><div class="muted">Позиций в каталоге</div><div class="num">{len(gifts)}</div></div></section><section class="card"><h2>Добавить позицию в каталог</h2><form method="post" action="/admin/gifts"><input type="hidden" name="csrf" value="{token}"><label>Название</label><input name="title" maxlength="120" required><label>Описание</label><textarea name="description" maxlength="500"></textarea><label>Цена (Stars)</label><input name="price_stars" type="number" min="1" max="1000000" value="13" required><label>Количество доступных единиц</label><input name="stock" type="number" min="0" max="10000" value="0" required><label>URL картинки</label><input name="image_url" maxlength="1000" placeholder="https://..."><button>Добавить позицию</button></form></section><section class="card"><h2>Каталог</h2><div class="scroll"><table><thead><tr><th>Редактирование товара</th></tr></thead><tbody>{gift_rows}</tbody></table></div></section><section class="card"><h2>Заявки</h2><div class="scroll"><table><thead><tr><th>ID</th><th>Участник</th><th>Позиция</th><th>Статус</th><th>Действие</th></tr></thead><tbody>{request_rows}</tbody></table></div></section><p class="muted">Заявки обрабатываются вручную в порядке поступления. Никаких случайных выборов или платежей.</p></main></body></html>"""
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
    async with Session() as session:
        req = await session.get(GiftRequest, request_id)
        if not req:
            raise HTTPException(status_code=404, detail="Request not found")
        if new_status == "approved":
            if req.status != "pending":
                raise HTTPException(status_code=409, detail="Request is not pending")
            gift = await session.get(GiftItem, req.gift_id)
            if not gift or not gift.active or gift.stock <= 0:
                raise HTTPException(status_code=409, detail="No stock available")
            gift.stock -= 1
        elif new_status == "delivered" and req.status != "approved":
            raise HTTPException(status_code=409, detail="Request must be approved first")
        elif new_status == "rejected" and req.status != "pending":
            raise HTTPException(status_code=409, detail="Request is not pending")
        req.status = new_status
        await session.commit()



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
