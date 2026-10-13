# RAF SENTRY — Render deployment

Python Discord bot with deterministic responses, moderation, intelligence records, an HTTP health endpoint, and an **experimental browserless GeoFS multiplayer probe**.

## Deploy to Render
1. Create a **Web Service** connected to `PilotOfTheCars/RAF-SENTRY`.
2. Choose **Docker** runtime and the **Free** instance if available.
3. Set `DISCORD_BOT_TOKEN` as a Render secret. Never put it in GitHub or public chat.
4. Set health check path to `/health`.
5. Deploy and check `/health` plus Render logs.

Render supplies `PORT`; the service listens on `0.0.0.0`.

## Discord systems
Core: `/sentry_help`, `/sentry_status`, `/sentry_identify`, `/sentry_contact`, `/sentry_history`, `/sentry_scramble`.

Moderation: `/sentry_warn`, `/sentry_timeout`, `/sentry_kick`, `/sentry_ban`, `/sentry_announce`, `/sentry_modhistory`.

Intelligence: `/sentry_pilot`, `/sentry_profile_set`, `/sentry_event`, `/sentry_events`, `/sentry_note`, `/sentry_notes`, `/sentry_gmrp`.

Radar: `/sentry_satellite`, `/sentry_radar`, `/sentry_track`.

## Experimental headless GeoFS probe
The probe is deliberately disabled by default. It does not launch Chromium, Cesium, WebGL, or a GeoFS tab. It sends a tiny multiplayer-style update payload to a deployment-configured URL and parses response objects containing fields such as `myId`, `userCount`, and `users`.

Configure with:

- `GEOFS_HEADLESS_ENABLED=true`
- `GEOFS_MULTIPLAYER_URL=<current multiplayer update URL>`
- `GEOFS_LAT`, `GEOFS_LON`, `GEOFS_ALT_M`
- `GEOFS_POLL_SECONDS=0.5`

The current prototype intentionally contains **no account/session credential handling** and no authentication bypass. If the current service requires an authenticated normal GeoFS session, add only an authorised integration after the authentication method has been validated.

The response cache is RAM-conscious: contacts expire after 30 seconds and only minimal callsign/aircraft/position data are retained. Chat messages are not stored by the probe.

## Security and limitations
- SQLite on Render Free is ephemeral and may disappear on restart or redeployment.
- Member/message-content intents default off unless explicitly configured.
- Automod is opt-in.
- Headless GeoFS collection is experimental until a live response is observed on Render.
- A received callsign is not authenticated identity proof.
- SENTRY distinguishes manual/assessed intelligence from verified live observations.
- The GMRP Code remains authoritative; SENTRY does not validate combat.
- Render free hosting and external uptime checks do not guarantee continuous uptime.

## Local
`python -m pip install -r requirements.txt`

Set `DISCORD_BOT_TOKEN`, then run `python bot.py`.

Tests: `python -m unittest discover -s tests -v`.
