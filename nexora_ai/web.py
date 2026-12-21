import logging
import os
from urllib.parse import urlsplit

from aiohttp import web
from aiogram import Bot
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

from main import dp, init_db
from ai_client import close_http_session
from config import BOT_TOKEN
from miniapp import setup_miniapp_routes

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("nexora.web")

WEBHOOK_PATH = "/telegram/webhook"
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
PUBLIC_URL = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")


async def on_startup(bot: Bot) -> None:
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Add it in Render environment variables.")
    if not PUBLIC_URL:
        raise RuntimeError("RENDER_EXTERNAL_URL is missing.")
    await init_db()

    # Identify the configured bot without ever logging its token.
    me = await bot.get_me()
    log.info("Telegram token belongs to bot username=@%s id=%s", me.username, me.id)

    target_url = f"{PUBLIC_URL}{WEBHOOK_PATH}"
    await bot.set_webhook(
        target_url,
        secret_token=WEBHOOK_SECRET or None,
        drop_pending_updates=True,
    )

    # Verify Telegram's stored webhook configuration; never print credentials.
    info = await bot.get_webhook_info()
    parsed = urlsplit(info.url) if info.url else None
    safe_target = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed else "(empty)"
    log.info(
        "Telegram webhook verified: url=%s pending_updates=%s last_error=%s",
        safe_target,
        info.pending_update_count,
        info.last_error_message or "(none)",
    )
    log.info("NEXORA AI webhook configured")


async def on_shutdown(bot: Bot) -> None:
    # Do not delete the webhook during a rolling deploy: an old instance
    # shutting down could erase the webhook registered by the new instance.
    await close_http_session()
    await bot.session.close()


def create_app() -> web.Application:
    bot = Bot(BOT_TOKEN)
    app = web.Application()
    handler = SimpleRequestHandler(
        dispatcher=dp,
        bot=bot,
        secret_token=WEBHOOK_SECRET or None,
    )
    handler.register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    setup_miniapp_routes(app)
    app.router.add_get("/health", lambda request: web.json_response({"status": "ok", "service": "nexora-ai"}))
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
