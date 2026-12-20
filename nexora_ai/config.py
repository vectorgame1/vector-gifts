import os

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DB_PATH = os.getenv("DB_PATH", "nexora.sqlite3")
ADMIN_IDS = {
    int(value.strip())
    for value in os.getenv("ADMIN_IDS", "").split(",")
    if value.strip().isdigit()
}

# Mistral-compatible AI provider
AI_API_KEY = os.getenv("AI_API_KEY", "").strip()
AI_BASE_URL = os.getenv("AI_BASE_URL", "https://api.mistral.ai/v1").strip()
AI_MODEL = os.getenv("AI_MODEL", "mistral-small-latest").strip()

# Telegram Stars prices (whole Stars). Keep checkout disabled until prices are explicitly set.
PLUS_PRICE_STARS = max(0, int(os.getenv("PLUS_PRICE_STARS", "75") or "75"))
PRO_PRICE_STARS = max(0, int(os.getenv("PRO_PRICE_STARS", "150") or "150"))
SUPPORT_USERNAME = os.getenv("SUPPORT_USERNAME", "").strip().lstrip("@")
