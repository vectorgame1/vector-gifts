# NEXORA AI — Telegram bot starter

Multilingual Telegram bot foundation in the VECTOR-inspired black/gold brand direction.

## Included
- /start welcome and inline main menu
- Russian, Belarusian, English, and Polish interface
- Automatic language detection and manual language selection
- SQLite user registry and saved language
- Basic admin user count via /admin
- AI provider intentionally not connected yet

## Run locally
Python 3.11+ recommended.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r nexora_ai/requirements.txt
cp nexora_ai/.env.example nexora_ai/.env
```

Set BOT_TOKEN and ADMIN_IDS in the environment, then run:

```bash
cd nexora_ai
python main.py
```

Never commit a real bot token. SQLite is suitable for local development only; use a persistent database for production.

## Next steps
1. Select an AI provider that officially serves the operator's country.
2. Add secure API integration and per-user usage limits.
3. Add image generation after selecting a supported image provider.
4. Add subscription billing only after reviewing Telegram and local legal requirements.
