# TelePulse Agency OS

Multi-client Telegram channel automation: landing pages, join-request approval bot,
ad attribution, Meta Pixel + Conversions API, reports and member management.
FastAPI + SQLite + plain HTML/JS (no build step).

## Run on your computer

Needs Python 3.10 or newer.

    python -m venv .venv
    .venv\Scripts\activate          # Windows
    source .venv/bin/activate       # Mac / Linux
    pip install -r requirements.txt
    python run.py

On Windows you can instead double-click `start.bat`.

Open http://127.0.0.1:8000. The first run creates `.env` in **demo mode**:

| Role   | Email                 | Password     |
|--------|-----------------------|--------------|
| Admin  | admin@telepulse.agency | Admin@12345 |
| Client | client@apexcrypto.io  | Client@12345 |

## Go live

Demo passwords are public knowledge, so never expose a demo database to the internet.

1. Edit `.env`: `SEED_DEMO_DATA=false`, set `ADMIN_EMAIL`, `ADMIN_PASSWORD`,
   `PUBLIC_BASE_URL=https://your-domain`, and a long random `APP_SECRET_KEY`.
2. If you already ran demo mode, delete the `data/` and `uploads/` folders first.
3. Start with `docker compose up -d --build` (or `python run.py` under systemd).
4. Put an https reverse proxy in front. Caddy example:

       your-domain.com {
           reverse_proxy 127.0.0.1:8000
       }

5. With Docker, set `FORWARDED_ALLOW_IPS=*` in `.env` so visitor IPs are recorded
   (safe here because the port is bound to 127.0.0.1 only).

Run a **single process** (the default). Delayed approvals are scheduled in memory and
SQLite is the database, so do not start several workers.

## Forgot the admin password

Set `ADMIN_EMAIL`, `ADMIN_PASSWORD` (8+ characters) and `ADMIN_RESET_PASSWORD=true`, restart,
sign in, then remove `ADMIN_RESET_PASSWORD`.

## Connect a Telegram channel

1. Create a bot with @BotFather and copy the token.
2. Add the bot to your channel as administrator with the "invite users" and "ban users" rights.
3. In the dashboard open **Telegram Bot Automation**, paste the token and channel ID
   (starts with `-100`), tick **Bot Active**, save, then **Check Bot Health**.
4. The webhook is registered on save when `PUBLIC_BASE_URL` is https.

The welcome message is sent at approval time. Telegram only lets a bot message a
requester for 5 minutes, so with a longer approval delay (or manual approval) it is
sent as soon as the request arrives.

## Connect Meta

In **Meta Pixel & CAPI** enter the Pixel ID and CAPI access token. Use a Test Event
Code from Events Manager while testing; simulated events are never sent to Meta without one.
`META_GRAPH_VERSION` in `.env` controls the API version.

## Custom HTML landing pages

Add `data-join-btn="1"` to your button. These pages run in a browser sandbox so their
scripts can never reach a logged-in dashboard session. Because of that, cookies and
localStorage are unavailable to them, and the Meta browser Pixel may not be able to set
its cookies there. Use the built-in templates when Pixel matching matters most.

## Tests

    pip install -r requirements-dev.txt
    pytest

## Backup

Copy `data/` (database and secret key) and `uploads/`. Without the same secret key,
saved bot and CAPI tokens cannot be decrypted.
