# NEXORA AI — Telegram AI assistant

Python 3.11+ · aiogram 3 · SQLite · Cloudflare Workers AI · optional TryFlama chat · Telegram Stars

## Features

- Localized interface: Russian and English. Unsupported Telegram locales default to Russian.
- AI Chat and AI Writer with per-user conversation context; `/newchat` clears saved context.
- Daily AI request limits: FREE 20, PLUS 100, PRO 300.
- Image generation, photo analysis, audio transcription, and PowerPoint presentations (plan limits apply).
- Telegram Stars checkout (`XTR`) for PLUS (75 Stars) and PRO (150 Stars), each valid for 30 days without automatic renewal.
- Server-side payment validation, duplicate-charge protection, and payment history.
- `/admin` aggregate dashboard restricted to IDs in `ADMIN_IDS`.
- `/settings` for AI mode, language, and conversation-history controls.
- `/privacy`, `/terms`, `/paysupport`, and `/support` help users understand data handling and get assistance.

## AI provider configuration

- Primary Cloudflare credentials (`CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`) are used for image generation.
- Secondary Cloudflare credentials (`CF_ACCOUNT_ID_2`, `CF_API_TOKEN_2`) are used for photo analysis, audio transcription, and fallback chat.
- `TRYFLAMA_API_KEY` is optional for chat. When configured, it is tried first; Cloudflare is the fallback.
- Never commit real tokens or send them in chat.

## Local setup

```bash
python -m venv .venv
# Windows: .venv\\Scripts\\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set the required environment variables in `.env` or your hosting provider's secret settings. Start the bot with:

```bash
python main.py
```

## Validation

From the `nexora_ai` directory:

```bash
python -m unittest discover -v
python -m compileall -q .
```

## Production notes

1. Use persistent storage for SQLite. WAL mode and a busy timeout improve concurrent access, but SQLite remains a single-host database; migrate to a managed database before running multiple instances.
2. Keep `ADMIN_IDS` limited to trusted administrators.
3. Review Telegram's current Stars requirements: https://core.telegram.org/bots/payments-stars
4. Keep `/paysupport` available for payment questions.
5. AI prompts and media are sent to the configured AI providers; explain this to users and avoid collecting sensitive data.
6. Verify all provider quotas, terms, and availability before enabling public use. No provider should be assumed to be unlimited or permanently free.

See `.env.example` for the supported environment variables.
