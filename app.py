import asyncio
import hashlib
import hmac
import logging
import os
import random
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from html import escape
from urllib.parse import quote

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from fastapi import Depends, FastAPI, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, UniqueConstraint, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("vector-gifts")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
BOT_USERNAME = os.getenv("BOT_USERNAME", "vctorw").lstrip("@")
APP_ENV = os.getenv("APP_ENV", "development")
DATA_READY = bool(os.getenv("DATABASE_URL")) or APP_ENV != "production"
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


class DailyEntry(Base):
    __tablename__ = "daily_entries"
    __table_args__ = (UniqueConstraint("telegram_id", "entry_date", name="uq_daily_user_date"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(ForeignKey("users.telegram_id"), index=True)
    entry_date: Mapped[date] = mapped_column(Date, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class Winner(Base):
    __tablename__ = "winners"
    __table_args__ = (UniqueConstraint("draw_date", name="uq_winner_draw_date"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    draw_date: Mapped[date] = mapped_column(Date, index=True)
    telegram_id: Mapped[int] = mapped_column(Integer)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str] = mapped_column(String(128), default="")
    prize_title: Mapped[str] = mapped_column(String(180))
    status: Mapped[str] = mapped_column(String(20), default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


router = Router()
bot: Bot | None = None
dp = Dispatcher()
dp.include_router(router)

TEXT = {
    "ru": {
        "welcome": "Добро пожаловать в <b>VECTOR GIFTS</b> — пространство бесплатных розыгрышей и коллекций подарков.",
        "daily": "🎁 <b>Daily Case</b>\n\nУчастие бесплатное — одна заявка в день по UTC. Нажми кнопку ниже, чтобы зарегистрировать участие.",
        "entered": "✅ Заявка на сегодня зарегистрирована! Результаты публикуются в разделе «Победители».",
        "already": "Ты уже зарегистрировал заявку на сегодня. Возвращайся завтра!",
        "profile": "👤 <b>Профиль</b>\nID: <code>{id}</code>\nЯзык: {lang}\nЗаявок всего: {entries}",
        "winners": "🏆 <b>Последние победители</b>\n{items}",
        "no_winners": "Победителей пока нет. Следи за обновлениями!",
        "cases": "🎀 <b>Коллекции VECTOR</b>\n\n🧸 Teddy — коллекция мишек\n🌹 Rose — коллекция роз\n💎 Diamond — коллекция алмазов\n🍰 Cake — коллекция тортов\n\nКаталог носит ознакомительный характер. Бесплатные розыгрыши публикуются отдельно.",
        "about": "VECTOR GIFTS — независимый Telegram-проект. Участие в Daily Case бесплатное. Один пользователь может подать одну заявку в день по UTC. Призы и сроки выдачи указываются в объявлении конкретного розыгрыша.",
        "menu": "Выбери раздел:",
        "language": "Выбери язык / Choose language:",
        "lang_set": "Язык обновлён.",
        "unknown": "Не удалось выполнить действие. Попробуй ещё раз."
    },
    "en": {
        "welcome": "Welcome to <b>VECTOR GIFTS</b> — a place for free giveaways and gift collections.",
        "daily": "🎁 <b>Daily Case</b>\n\nEntry is free — one entry per UTC day. Tap below to register.",
        "entered": "✅ Your entry for today is registered! Results appear in Winners.",
        "already": "You already entered today. Come back tomorrow!",
        "profile": "👤 <b>Profile</b>\nID: <code>{id}</code>\nLanguage: {lang}\nTotal entries: {entries}",
        "winners": "🏆 <b>Recent winners</b>\n{items}",
        "no_winners": "No winners yet. Stay tuned!",
        "cases": "🎀 <b>VECTOR Collections</b>\n\n🧸 Teddy — teddy collection\n🌹 Rose — rose collection\n💎 Diamond — diamond collection\n🍰 Cake — cake collection\n\nThis is an informational catalog. Free giveaways are announced separately.",
        "about": "VECTOR GIFTS is an independent Telegram project. Daily Case entry is free. Each user may submit one entry per UTC day. Prize details and delivery terms are stated in each giveaway announcement.",
        "menu": "Choose a section:",
        "language": "Choose language / Выбери язык:",
        "lang_set": "Language updated.",
        "unknown": "Something went wrong. Please try again."
    }
}


def tr(lang: str, key: str) -> str:
    return TEXT.get(lang, TEXT["ru"]).get(key, TEXT["ru"][key])


def main_keyboard(lang: str) -> InlineKeyboardMarkup:
    labels = {
        "ru": [("🎁 Daily Case", "daily"), ("🎀 Каталог", "cases"), ("🏆 Победители", "winners"),
               ("👤 Профиль", "profile"), ("ℹ️ О проекте", "about"), ("🌐 Язык", "language")],
        "en": [("🎁 Daily Case", "daily"), ("🎀 Collections", "cases"), ("🏆 Winners", "winners"),
               ("👤 Profile", "profile"), ("ℹ️ About", "about"), ("🌐 Language", "language")]
    }
    rows = [[InlineKeyboardButton(text=label, callback_data=action)] for label, action in labels.get(lang, labels["ru"])]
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


@router.message(CommandStart())
async def start(message: Message):
    user = await save_user(message.from_user)
    await message.answer(tr(user.language, "welcome"), reply_markup=main_keyboard(user.language))


@router.callback_query(F.data.in_({"language", "set_ru", "set_en"}))
async def language_handler(callback: CallbackQuery):
    if callback.data == "language":
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🇷🇺 Русский", callback_data="set_ru"),
             InlineKeyboardButton(text="🇬🇧 English", callback_data="set_en")]
        ])
        await callback.message.edit_text(TEXT["ru"]["language"], reply_markup=keyboard)
    else:
        lang = "ru" if callback.data == "set_ru" else "en"
        user = await save_user(callback.from_user, lang)
        await callback.message.edit_text(tr(lang, "lang_set"), reply_markup=main_keyboard(lang))
    await callback.answer()


@router.callback_query(F.data == "daily")
async def daily_handler(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    lang = user.language
    if not DATA_READY:
        notice = "Сервис настраивается: заявки пока не принимаются." if lang == "ru" else "Setup in progress: entries are temporarily disabled."
        await callback.message.edit_text(notice, reply_markup=main_keyboard(lang))
        await callback.answer()
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Участвовать бесплатно" if lang == "ru" else "Enter for free", callback_data="daily_enter")],
        [InlineKeyboardButton(text="← Меню" if lang == "ru" else "← Menu", callback_data="menu")]
    ])
    await callback.message.edit_text(tr(lang, "daily"), reply_markup=keyboard)
    await callback.answer()


@router.callback_query(F.data == "daily_enter")
async def enter_daily(callback: CallbackQuery):
    if not DATA_READY:
        await callback.answer("Заявки пока отключены / Entries are not enabled yet", show_alert=True)
        return
    user = await save_user(callback.from_user)
    today = datetime.now(timezone.utc).date()
    async with Session() as session:
        session.add(DailyEntry(telegram_id=user.telegram_id, entry_date=today))
        try:
            await session.commit()
            message = tr(user.language, "entered")
        except IntegrityError:
            await session.rollback()
            message = tr(user.language, "already")
    await callback.message.edit_text(message, reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "profile")
async def profile_handler(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    async with Session() as session:
        total = await session.scalar(select(func.count(DailyEntry.id)).where(DailyEntry.telegram_id == user.telegram_id)) or 0
    lang_name = "Русский" if user.language == "ru" else "English"
    await callback.message.edit_text(tr(user.language, "profile").format(id=user.telegram_id, lang=lang_name, entries=total),
                                     reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "winners")
async def winners_handler(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    async with Session() as session:
        rows = (await session.scalars(select(Winner).order_by(Winner.draw_date.desc()).limit(8))).all()
    if rows:
        lines = []
        for winner in rows:
            name = "@" + winner.username if winner.username else winner.first_name or f"ID {winner.telegram_id}"
            lines.append(f"• {escape(name)} — {escape(winner.prize_title)} ({winner.draw_date.isoformat()})")
        items = "\n".join(lines)
    else:
        items = tr(user.language, "no_winners")
    await callback.message.edit_text(tr(user.language, "winners").format(items=items), reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "cases")
async def cases_handler(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.edit_text(tr(user.language, "cases"), reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "about")
async def about_handler(callback: CallbackQuery):
    user = await save_user(callback.from_user)
    await callback.message.edit_text(tr(user.language, "about"), reply_markup=main_keyboard(user.language))
    await callback.answer()


@router.callback_query(F.data == "menu")
async def menu_handler(callback: CallbackQuery):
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
    polling_task = None
    if BOT_TOKEN:
        bot = Bot(BOT_TOKEN)
        polling_task = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
        log.info("Telegram polling started")
    else:
        log.warning("BOT_TOKEN is not set; Telegram bot polling is disabled")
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
    return {"ok": True, "service": "vector-gifts", "bot_configured": bool(BOT_TOKEN)}


@app.get("/", response_class=HTMLResponse)
async def landing():
    return HTMLResponse("""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>VECTOR GIFTS</title><style>
    *{box-sizing:border-box}body{margin:0;background:#f7f7f8;color:#171719;font-family:Inter,Arial,sans-serif}.wrap{max-width:1080px;margin:auto;padding:28px}.nav{display:flex;justify-content:space-between;align-items:center;padding:18px 0}.logo{font-weight:900;letter-spacing:.22em}.pill{border:1px solid #ddd;border-radius:99px;padding:9px 14px;color:#444;text-decoration:none;font-size:13px}.hero{margin:9vh 0 7vh;padding:54px;border:1px solid #e6e6e8;border-radius:28px;background:linear-gradient(135deg,#fff,#f0f0f2)}.eyebrow{letter-spacing:.2em;color:#888;font-size:12px}.hero h1{font-size:clamp(42px,8vw,82px);letter-spacing:-.07em;margin:18px 0}.hero p{color:#666;max-width:560px;line-height:1.7}.cta{display:inline-block;margin-top:18px;background:#171719;color:#fff;text-decoration:none;padding:14px 20px;border-radius:12px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:14px}.tile{background:#fff;border:1px solid #e7e7e9;border-radius:18px;padding:22px}.tile b{display:block;margin:10px 0}.tile p,footer{color:#777;font-size:14px;line-height:1.6}footer{padding:42px 0}</style></head><body><main class="wrap"><nav class="nav"><div class="logo">VECTOR</div><a class="pill" href="https://t.me/""" + escape(BOT_USERNAME) + """">Telegram ↗</a></nav><section class="hero"><div class="eyebrow">VECTOR / GIFTS</div><h1>Gifts.<br>Made special.</h1><p>Бесплатные розыгрыши, тематические коллекции и прозрачная история результатов. Free giveaways, themed collections and transparent results.</p><a class="cta" href="https://t.me/""" + escape(BOT_USERNAME) + """">Открыть Telegram ↗</a></section><section class="grid"><article class="tile"><span>🎁</span><b>Daily Case</b><p>Бесплатная заявка один раз в день.</p></article><article class="tile"><span>🎀</span><b>Collections</b><p>Teddy · Rose · Diamond · Cake</p></article><article class="tile"><span>🏆</span><b>Winners</b><p>История опубликованных результатов.</p></article></section><footer>VECTOR GIFTS · Participation is free. Giveaway terms are published with each event.</footer></main></body></html>""")


@app.get("/admin", response_class=HTMLResponse)
async def admin_dashboard(_: str = Depends(require_admin)):
    today = datetime.now(timezone.utc).date()
    async with Session() as session:
        users = await session.scalar(select(func.count(User.telegram_id))) or 0
        entries_today = await session.scalar(select(func.count(DailyEntry.id)).where(DailyEntry.entry_date == today)) or 0
        total_entries = await session.scalar(select(func.count(DailyEntry.id))) or 0
        winners = (await session.scalars(select(Winner).order_by(Winner.draw_date.desc()).limit(10))).all()
        entries = (await session.execute(
            select(DailyEntry, User).join(User, User.telegram_id == DailyEntry.telegram_id)
            .where(DailyEntry.entry_date == today).order_by(DailyEntry.created_at.desc()).limit(100)
        )).all()
    winner_rows = "".join(
        f"<tr><td>{w.draw_date}</td><td>{escape(w.first_name or '')} @{escape(w.username or '—')}</td><td>{escape(w.prize_title)}</td><td>{escape(w.status)}"
        + (f"<form method='post' action='/admin/winner/{w.id}/delivered'><input type='hidden' name='csrf' value='{token}'><button type='submit'>Подтвердить выдачу</button></form>" if w.status == "pending" else "")
        + "</td></tr>"
        for w in winners
    ) or "<tr><td colspan='4'>Пока нет победителей</td></tr>"
    entry_rows = "".join(
        f"<tr><td>{e.telegram_id}</td><td>{escape(u.first_name or '')}</td><td>@{escape(u.username or '—')}</td><td>{e.created_at.strftime('%H:%M UTC') if e.created_at else '—'}</td></tr>"
        for e, u in entries
    ) or "<tr><td colspan='4'>Сегодня заявок пока нет</td></tr>"
    token = csrf_token()
    html = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>VECTOR Admin</title><style>
    *{{box-sizing:border-box}}body{{margin:0;background:#f5f5f6;color:#171719;font-family:Inter,Arial,sans-serif}}main{{max-width:1100px;margin:auto;padding:28px}}header{{display:flex;justify-content:space-between;align-items:center;margin:10px 0 28px}}.brand{{font-weight:900;letter-spacing:.2em}}.muted{{color:#888;font-size:13px}}.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}}.card{{background:white;border:1px solid #e5e5e7;border-radius:16px;padding:20px;margin-bottom:16px}}.num{{font-size:32px;font-weight:800;margin-top:8px}}h2{{font-size:17px}}table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{padding:11px 8px;text-align:left;border-bottom:1px solid #eee}}th{{color:#888;font-weight:600}}input{{padding:12px;border:1px solid #ddd;border-radius:9px;width:100%;margin:7px 0 14px}}button{{background:#171719;color:#fff;border:0;border-radius:10px;padding:13px 18px;cursor:pointer}}.danger{{color:#8a4d16;font-size:13px}}.scroll{{overflow:auto}}</style></head><body><main><header><div class="brand">VECTOR / ADMIN</div><div class="muted">UTC · {today}</div></header><section class="stats"><div class="card"><div class="muted">Пользователи</div><div class="num">{users}</div></div><div class="card"><div class="muted">Заявки сегодня</div><div class="num">{entries_today}</div></div><div class="card"><div class="muted">Всего заявок</div><div class="num">{total_entries}</div></div></section><section class="card"><h2>Провести бесплатный розыгрыш</h2><form method="post" action="/admin/draw"><input type="hidden" name="csrf" value="{token}"><label>Дата заявок (UTC)</label><input type="date" name="draw_date" value="{today}" required><label>Название реального приза</label><input name="prize_title" maxlength="180" placeholder="Например, Telegram Gift" required><button type="submit">Выбрать одного победителя</button></form><p class="danger">Розыгрыш доступен только при наличии реального приза. Результат фиксируется один раз на дату. После выбора организатор должен вручную подтвердить и выполнить выдачу.</p></section><section class="card"><h2>Заявки за сегодня ({entries_today})</h2><div class="scroll"><table><thead><tr><th>Telegram ID</th><th>Имя</th><th>Username</th><th>Время</th></tr></thead><tbody>{entry_rows}</tbody></table></div></section><section class="card"><h2>История победителей</h2><div class="scroll"><table><thead><tr><th>Дата</th><th>Участник</th><th>Приз</th><th>Статус</th></tr></thead><tbody>{winner_rows}</tbody></table></div></section><p class="muted">VECTOR GIFTS · Admin access protected</p></main></body></html>"""
    return HTMLResponse(html)


@app.post("/admin/draw")
async def draw_winner(
    draw_date: str = Form(...),
    prize_title: str = Form(...),
    csrf: str = Form(...),
    _: str = Depends(require_admin)
):
    if not csrf_valid(csrf):
        raise HTTPException(status_code=403, detail="Form expired. Reload the admin page.")
    try:
        selected_date = date.fromisoformat(draw_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date")
    prize_title = prize_title.strip()
    if not prize_title or len(prize_title) > 180:
        raise HTTPException(status_code=400, detail="Enter a valid prize title")
    async with Session() as session:
        existing = await session.scalar(select(Winner).where(Winner.draw_date == selected_date))
        if existing:
            raise HTTPException(status_code=409, detail="A winner has already been selected for this date")
        candidates = (await session.execute(
            select(DailyEntry, User).join(User, User.telegram_id == DailyEntry.telegram_id)
            .where(DailyEntry.entry_date == selected_date)
        )).all()
        if not candidates:
            raise HTTPException(status_code=400, detail="There are no entries for this date")
        entry, user = random.SystemRandom().choice(candidates)
        winner = Winner(draw_date=selected_date, telegram_id=user.telegram_id, username=user.username,
                        first_name=user.first_name, prize_title=prize_title, status="pending")
        session.add(winner)
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=409, detail="A winner has already been selected for this date")
    return RedirectResponse(url="/admin", status_code=303)


@app.post("/admin/winner/{winner_id}/delivered")
async def mark_delivered(winner_id: int, csrf: str = Form(...), _: str = Depends(require_admin)):
    if not csrf_valid(csrf):
        raise HTTPException(status_code=403, detail="Form expired. Reload the admin page.")
    async with Session() as session:
        winner = await session.get(Winner, winner_id)
        if not winner:
            raise HTTPException(status_code=404, detail="Winner not found")
        winner.status = "delivered"
        await session.commit()
    return RedirectResponse(url="/admin", status_code=303)
