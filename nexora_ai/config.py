import os

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = os.getenv("DB_PATH", "nexora.sqlite3")
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}


# Telegram Stars prices (whole Stars). Keep checkout disabled until prices are explicitly set.
PLUS_PRICE_STARS = max(0, int(os.getenv("PLUS_PRICE_STARS", "75") or "75"))
PRO_PRICE_STARS = max(0, int(os.getenv("PRO_PRICE_STARS", "150") or "150"))
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "").strip().lstrip("@")
