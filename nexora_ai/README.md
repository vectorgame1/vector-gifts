# NEXORA AI — Telegram AI assistant

Python 3.11+ · aiogram 3 · SQLite (starter) · Mistral-compatible Chat Completions · Telegram Stars

## Features in this branch

- Multilingual Telegram interface: Russian, Belarusian, English, and Polish.
- AI Chat and AI Writer modes using the configured Mistral-compatible API.
- Short in-process conversation context; `/newchat` clears it.
- Per-user daily request quotas: FREE 20, PLUS 100, PRO 300. Each Telegram account has its own counter, reset daily in UTC.
- Telegram Stars invoices (`XTR`) for PLUS (100 Stars) and PRO (250 Stars) digital AI service plans.
- Server-side pre-checkout validation, successful-payment verification, duplicate-charge protection, and payment history.
- 30-day plans are one-time purchases and do **not** auto-renew.
- `/terms` and `/paysupport` commands.

Image generation is not connected in this branch. It needs a separate image provider, API key, and usage-cost limits.

## Local setup

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set `BOT_TOKEN`, `AI_API_KEY`, and optionally `ADMIN_IDS` in `.env`. Never commit real secrets.

Default prices:
- `PLUS_PRICE_STARS=100`
- `PRO_PRICE_STARS=250`

You can override these values with environment variables. Digital goods and services inside Telegram must be sold in Telegram Stars with currency `XTR`.

Run:

```bash
python main.py
```

## Important production checklist

1. Configure secrets only in the hosting provider's environment settings.
2. Set `PLUS_PRICE_STARS=100` and `PRO_PRICE_STARS=250` in the hosting environment if those variables are already defined there; environment values override code defaults.
3. Attach persistent storage or migrate SQLite to PostgreSQL before a public launch.
4. Test invoices and payment handling before accepting live payments.
5. Keep `/paysupport` available and respond to payment issues.
6. Review Telegram's current Stars requirements: https://core.telegram.org/bots/payments-stars
7. Add a dedicated image-generation provider before advertising AI Images as available.

## Environment variables

See `.env.example`.
