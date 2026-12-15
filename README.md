# VECTOR GIFTS

A bilingual (RU/EN) Telegram gift catalog with a protected web admin panel.

## MVP features

- Telegram bot menu: gift catalog, my requests, profile, about, language.
- Users can submit free requests for specific catalog items.
- Admin reviews requests in submission order and manually approves or rejects them.
- Approving a request reserves one unit from available stock.
- Admin can confirm delivery.
- Public landing page, health endpoint, and password-protected admin panel.
- No paid openings, wagers, random winner selection, or chance-based prize mechanics.

## Local setup

Python 3.12+ is recommended.

\`\`\`bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
\`\`\`

Set \`BOT_TOKEN\` from BotFather, choose a strong \`ADMIN_PASSWORD\`, and configure a persistent PostgreSQL \`DATABASE_URL\` before using the bot. Never commit the real \`.env\` file or share the bot token.

Run:

\`\`\`bash
uvicorn app:app --reload
\`\`\`

Open \`http://127.0.0.1:8000\` for the landing page and \`http://127.0.0.1:8000/admin\` for the admin panel.

## Render deployment

The included \`render.yaml\` describes a free web service. Configure these environment variables in Render:

- \`BOT_TOKEN\`: Telegram bot token (secret)
- \`ADMIN_PASSWORD\`: unique admin password (secret)
- \`BOT_USERNAME\`: public Telegram username without @
- \`DATABASE_URL\`: persistent PostgreSQL connection string, preferably the internal URL when hosted in the same Render region
- \`APP_ENV\`: \`production\`

The app deliberately keeps bot polling and admin operations disabled in production until a persistent \`DATABASE_URL\` is configured. Do not use an ephemeral SQLite file for live requests.

## Privacy and request rules

The MVP stores Telegram user ID, public username, first name, language, catalog requests, and request status. It does not collect phone numbers, addresses, or payment information. A request is free and does not guarantee fulfillment; an admin must confirm availability and approve it.
