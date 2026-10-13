# RAF SENTRY v0.1 — Render-ready

Python Discord bot with deterministic responses, force classification, manual encounter records and an HTTP health endpoint. **No live GeoFS radar or moderation automation yet.**

## Deploy to Render
1. Create a **Web Service** connected to `PilotOfTheCars/RAF-SENTRY`.
2. Choose **Docker** runtime and the **Free** instance if available.
3. Set the environment secret `DISCORD_BOT_TOKEN` to a **newly reset token**. Never put it in GitHub or public chat.
4. Optionally set `SENTRY_DB_PATH=/tmp/sentry.sqlite3` (ephemeral data, resets on redeploy/restart). For production history, migrate to an external persistent database.
5. Set health check path to `/health`.
6. Deploy; visit `https://<your-service>.onrender.com/health`. It reports whether Discord is connected.
7. Optional: configure an external HTTP monitor. **Periodic pings are not a 24/7 guarantee** and may consume the entire free monthly allowance.

Render supplies the `PORT` variable; the service listens on `0.0.0.0`. Root `/` and `/health` are public, read-only endpoints.

## Local
`python -m pip install -r requirements.txt`; set `DISCORD_BOT_TOKEN`; run `python bot.py`.
Run tests: `python -m unittest discover -s tests -v`.

## Security and limitations
- The Discord token is never committed. Reset any previously disclosed token.
- No administrator permission is required. Only staff with Manage Server permission can manually log contacts or issue scramble messages.
- No `@everyone` mentions are sent by v0.1, even if the bot has that permission.
- Member and message-content intents default off; only enable them if needed and enabled in the Discord Developer Portal.
- Render free service instances may sleep, restart, exhaust allowance, or change availability; HTTP monitoring does not guarantee continuous Discord Gateway connectivity.
- SQLite on free Render instances is ephemeral. Data may disappear on restart or redeployment.
- The GMRP Code remains authoritative; this bot does not validate combat. UTP hostile classification is RAF operational policy, not an engagement authorisation.


## v0.2 staff moderation (lightweight)
Commands: `/sentry_warn`, `/sentry_timeout`, `/sentry_kick`, `/sentry_ban`, `/sentry_announce`, `/sentry_modhistory`. Permissions are checked on the invoking user; kick/ban/announce require `confirm=true`. `@everyone` requires `everyone=true` and the staff member's Mention Everyone permission. The bot also needs the matching Discord permissions and role hierarchy. Optional `SENTRY_MOD_LOG_CHANNEL_ID` sends log messages to a channel in the same server. Audit records are stored in SQLite; on Render Free these records are **not durable** across instance replacement or redeployment. This version does not run automated message scanning and does not need privileged member/message content intents.

After GitHub pushes, Render normally redeploys automatically if auto-deploy is enabled. Check `/health` and Render logs. Newly synced global Discord commands may take time to appear.
