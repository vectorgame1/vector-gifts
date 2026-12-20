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
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from aiohttp import web

from config import BOT_TOKEN, DB_PATH

log = logging.getLogger("nexora.verification")
TURNSTILE_SITE_KEY = os.getenv("TURNSTILE_SITE_KEY", "").strip()
TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY", "").strip()
PUBLIC_URL = os.getenv("RENDER_EXTERNAL_URL", "https://nexora-ai-3628.onrender.com").rstrip("/")
MINIAPP_URL = os.getenv("NEXORA_MINIAPP_URL", f"{PUBLIC_URL}/miniapp").strip()


def verification_enabled() -> bool:
    return bool(BOT_TOKEN and TURNSTILE_SITE_KEY and TURNSTILE_SECRET_KEY and MINIAPP_URL)


def verification_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(
            text="🛡 Пройти проверку",
            web_app=WebAppInfo(url=MINIAPP_URL),
        )
    ]])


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


async def miniapp_page(request: web.Request) -> web.Response:
    site_key = TURNSTILE_SITE_KEY
    if not verification_enabled():
        body = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
        <title>NEXORA AI</title><style>body{margin:0;background:#0b1220;color:#eaf1ff;font:16px system-ui;display:grid;min-height:100vh;place-items:center}
        main{max-width:360px;padding:28px;border:1px solid #344763;border-radius:20px;background:#142238;text-align:center}</style>
        <main><h2>NEXORA AI</h2><p>Проверка ещё не настроена. Администратору нужно добавить ключи Cloudflare Turnstile в настройки сервиса.</p></main>"""
        return web.Response(text=body, content_type="text/html")
    body = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="dark"><title>NEXORA AI · Проверка</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>
<style>
*{{box-sizing:border-box}}body{{margin:0;min-height:100vh;padding:24px;background:radial-gradient(circle at 50% 0,#29466b,#0a1220 62%);color:#f3f7ff;font:15px system-ui,-apple-system,sans-serif;display:grid;place-items:center}}
.card{{width:min(100%,420px);padding:28px 22px;border:1px solid #385574;border-radius:24px;background:linear-gradient(145deg,#172b43,#101a29);text-align:center;box-shadow:0 20px 60px #0007}}
.logo{{font-size:12px;letter-spacing:.28em;color:#a9caff;font-weight:800}}h1{{font-size:27px;margin:12px 0 8px}}p{{color:#aebfd3;line-height:1.55}}.shield{{font-size:42px;margin:16px}}#captcha{{display:flex;justify-content:center;min-height:66px;margin:18px 0}}#status{{font-size:13px;min-height:22px;color:#a9caff}}button{{border:0;border-radius:12px;padding:13px 18px;background:#dceaff;color:#102039;font-weight:800;width:100%}}
</style></head><body><main class="card"><div class="logo">N E X O R A &nbsp; A I</div><div class="shield">🛡️</div>
<h1>Проверка безопасности</h1><p>Подтверди, что ты настоящий пользователь. Это нужно сделать один раз для своего аккаунта Telegram.</p>
<div id="captcha"></div><div id="status">Загружаем проверку…</div></main>
<script>
const tg=window.Telegram?.WebApp;tg?.ready();tg?.expand();
const statusEl=document.getElementById('status');
function setStatus(s){{statusEl.textContent=s;}}
if(!tg?.initData){{setStatus('Открой эту страницу через кнопку в Telegram.');}}
else if(!window.turnstile){{setTimeout(()=>{{if(!window.turnstile)setStatus('Не удалось загрузить проверку. Обнови Mini App.');}},2500);}}
function renderCaptcha(){{
 if(!window.turnstile||!tg?.initData)return;
 window.turnstile.render('#captcha',{{sitekey:'{site_key}',theme:'dark',callback:async token=>{{
  setStatus('Проверяем…');
  try{{
   const response=await fetch('/api/verify',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{initData:tg.initData,turnstileToken:token}})}});
   const data=await response.json();
   if(!response.ok||!data.ok)throw new Error(data.error||'Проверка не пройдена');
   setStatus('Готово! Возвращаемся в NEXORA AI…');
   tg.sendData('verified');
  }}catch(error){{setStatus(error.message||'Ошибка проверки. Попробуй ещё раз.');window.turnstile.reset();}}
 }},'expired-callback':()=>setStatus('Проверка истекла. Подтверди ещё раз.'),'error-callback':()=>setStatus('Ошибка Cloudflare. Обнови страницу.')}})
}}
const poll=setInterval(()=>{{if(window.turnstile){{clearInterval(poll);renderCaptcha();}}}},150);
</script></body></html>"""
    return web.Response(text=body, content_type="text/html")


async def verify_api(request: web.Request) -> web.Response:
    if not verification_enabled():
        return web.json_response({"ok": False, "error": "Verification is not configured"}, status=503)
    try:
        payload = await request.json()
        user_id = _validate_telegram_init_data(str(payload.get("initData", "")))
        token = str(payload.get("turnstileToken", "")).strip()
        if not token or len(token) > 4096:
            raise ValueError("Cloudflare challenge token is missing")
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        return web.json_response({"ok": False, "error": str(exc)}, status=400)

    timeout = aiohttp.ClientTimeout(total=12, connect=5)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                "https://challenges.cloudflare.com/turnstile/v0/siteverify",
                data={"secret": TURNSTILE_SECRET_KEY, "response": token},
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            ) as response:
                result = await response.json(content_type=None)
        if not isinstance(result, dict) or not result.get("success"):
            log.warning("Cloudflare Turnstile verification rejected: codes=%s", result.get("error-codes") if isinstance(result, dict) else "invalid_response")
            return web.json_response({"ok": False, "error": "Cloudflare не подтвердил проверку. Попробуй ещё раз."}, status=403)
        expected_host = urlsplit(PUBLIC_URL).hostname
        actual_host = result.get("hostname")
        if expected_host and actual_host and actual_host != expected_host:
            return web.json_response({"ok": False, "error": "Неверный домен проверки."}, status=403)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        log.warning("Cloudflare Turnstile request failed: %s", type(exc).__name__)
        return web.json_response({"ok": False, "error": "Cloudflare временно недоступен. Попробуй позже."}, status=502)

    async with aiosqlite.connect(DB_PATH) as db:
        cursor = await db.execute(
            "UPDATE users SET verified=1 WHERE telegram_id=?",
            (user_id,),
        )
        await db.commit()
        if cursor.rowcount != 1:
            return web.json_response({"ok": False, "error": "Пользователь не найден. Сначала отправь /start в боте."}, status=404)
    return web.json_response({"ok": True})


def setup_miniapp_routes(app: web.Application) -> None:
    app.router.add_get("/miniapp", miniapp_page)
    app.router.add_post("/api/verify", verify_api)
