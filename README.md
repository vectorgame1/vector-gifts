# VECTOR GIFTS

A bilingual (RU/EN) Telegram giveaway bot with a protected web admin panel.

## MVP features

- Telegram bot menu: Daily Case, collections, winners, profile, about, language.
- Free Daily Case: one entry per Telegram account per UTC day.
- Duplicate entries are blocked by a database uniqueness constraint.
- Web admin panel protected by HTTP Basic authentication.
- Admin can draw one winner for a date with a published real prize.
- Winners are recorded as pending until delivery is confirmed.
- Public landing page and health endpoint.

Paid random openings and paid entries are intentionally not implemented.

## Local setup

Python 3.12+ is recommended.

\`\`\`bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
cp .env.example .env
\`\`\`

Set \`BOT_TOKEN\` from BotFather and choose a strong \`ADMIN_PASSWORD\`. Never commit the real \`.env\` file or share the bot token.

Run:

\`\`\`bash
uvicorn app:app --reload
\`\`\`

Open \`http://127.0.0.1:8000\` for the landing page and \`http://127.0.0.1:8000/admin\` for the admin panel.

## Render deployment

The included \`render.yaml\` creates one free web service. Configure these environment variables in Render:

- \`BOT_TOKEN\`: Telegram bot token (secret)
- \`ADMIN_PASSWORD\`: unique admin password (secret)
- \`BOT_USERNAME\`: public Telegram username without @
- \`DATABASE_URL\`: persistent PostgreSQL connection string using the internal URL where available; the service also supports local SQLite for development.

A free Render web service may spin down when idle. For reliable long-term storage, attach a persistent PostgreSQL database before using the bot with real giveaway records. Do not rely on the local SQLite file on an ephemeral service for production.

## Time and giveaway rules

All Daily Case dates use UTC. Entries are free and limited to one per user per UTC date. An administrator should announce the prize, eligibility, closing time, winner-selection date, and delivery terms before the giveaway. Only draw when the advertised prize is actually available. The admin panel prevents a second winner from being recorded for the same date.

The current MVP stores Telegram user ID, public username, first name, language, and entry history. It does not collect phone numbers, addresses, or payment information.
