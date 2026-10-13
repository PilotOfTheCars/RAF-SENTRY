# RAF SENTRY v0.1

A deterministic, personality-driven Discord bot for GeoFS Military Roleplay. No AI API needed. **This release has no live GeoFS telemetry or radar.** Manual encounter records must never be presented as verified observations.

## Features
- `/sentry_help`, `/sentry_status`, `/sentry_identify`
- `/sentry_contact`, `/sentry_history`, `/sentry_scramble`
- 12 force tags + `[U]` / `[UTP]` classification
- Configurable response templates (`data/responses.json`)
- Per-server SQLite encounter counts
- Permission checks on manual reporting and scramble commands

## Local start
1. Install Python 3.12+.
2. `python -m pip install -r requirements.txt`
3. Set `DISCORD_BOT_TOKEN` in your shell or cloud host secret manager. **Never commit it.**
4. `python bot.py`
5. Invite the bot with `bot` and `applications.commands` scopes. It needs Send Messages and View Channels. Slash commands do not need privileged Message Content Intent.

## Deploy
Build with the included Dockerfile on a host supporting a **persistent background process**. Set `DISCORD_BOT_TOKEN` as a secret and mount persistent storage for SQLite; set `SENTRY_DB_PATH=/data/sentry.sqlite3`. Without a persistent volume, encounter history disappears on redeploy. This image has no web server; do not deploy it as a request/response-only serverless function. GitHub Actions is not a 24/7 bot host.

## Safety and accuracy
The GMRP Code is the normative reference; this bot does not enforce or validate RP combat. `[U]`/`[UTP]` are treated as hostile under RAF operational policy; this is distinct from legal conclusions. Force tags are user claims, not authenticated identities. The response engine never claims to observe live events. Do not store Discord tokens or private session credentials in source control.

## Tests
`python -m unittest discover -s tests -v`

## Next releases
v0.2: GMRP rules data, persistent structured events, permissions/roles, and more templates.
v0.3: verified GeoFS 3.9 read-only collector and chat interpretation.
v0.4: SENTRY SATELLITE browser, hub, web radar, and audited alert pipeline.
