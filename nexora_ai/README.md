# NEXORA AI — Telegram bot starter

Multilingual Telegram bot foundation in the VECTOR-inspired black/gold brand direction.

## Included
- /start welcome and inline main menu
- Russian, Belarusian, English, and Polish interface
- Automatic language detection and manual language selection
- SQLite user registry and saved language
- Basic admin user count via /admin
- Mistral AI chat adapter configured (API key still required)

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


## Connecting an AI provider

The bot is configured for Mistral AI Chat Completions.
Set these environment variables in your hosting dashboard (never commit real secrets):

- `AI_API_KEY`: secret API key
- `AI_BASE_URL`: defaults to `https://api.mistral.ai/v1`
- `AI_MODEL`: defaults to `mistral-small-latest`

The bot keeps a short conversation history in memory while the process is running.
This is a Mistral API integration, not an embedded copy of ChatGPT. A real API key is still required.
The account holder must confirm age, country availability, terms, and billing before use. API usage may be billed.


## Render deployment (Telegram polling worker)

This bot uses Telegram long polling, so deploy it as a **Background Worker**, not as a public web service.

In Render, connect this repository and select branch `nexora-ai`, set Root Directory to `nexora_ai`, Build Command to `pip install -r requirements.txt`, and Start Command to `python main.py`.

Add these environment variables in the Render Dashboard:
- `BOT_TOKEN` — Telegram bot token
- `ADMIN_IDS` — your Telegram numeric user ID(s), comma-separated
- `AI_API_KEY` — Mistral API key
- `AI_BASE_URL` — `https://api.mistral.ai/v1`
- `AI_MODEL` — `mistral-small-latest`
- `DB_PATH` — `/var/data/nexora.sqlite3` only if a persistent disk is attached; otherwise use `nexora.sqlite3` for a temporary prototype

**Important:** Render may charge for a continuously running worker. Review the current price in the Dashboard before applying. Without a persistent disk or external database, SQLite data can be lost when the service is recreated. Do not enter secrets in GitHub or in chat.
