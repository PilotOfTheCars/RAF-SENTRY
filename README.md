# RAF SENTRY — Render deployment

Python Discord bot with deterministic responses, moderation, intelligence records, an HTTP health endpoint, and an **experimental browserless GeoFS multiplayer client**.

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

Radar: `/sentry_satellite`, `/sentry_radar`, `/sentry_track`, plus `/radar` and `/api/radar`.

## Experimental headless GeoFS client
The client is deliberately disabled by default. It does not launch Chromium, Cesium, WebGL, or a GeoFS tab. It mirrors the normal multiplayer update shape using a **legitimate dedicated GeoFS account session** and converts every returned `users` record into a lightweight virtual radar aircraft in Python memory.

Configure with:

- `GEOFS_HEADLESS_ENABLED=true`
- `GEOFS_MULTIPLAYER_URL=https://mps.geo-fs.com/update?l=4`
- `GEOFS_ACCOUNT_ID=<dedicated SENTRY account id>`
- `GEOFS_SESSION_ID=<dedicated SENTRY session id>`
- `GEOFS_AIRCRAFT_ID=2`
- `GEOFS_LAT`, `GEOFS_LON`, `GEOFS_ALT_M`
- `GEOFS_POLL_SECONDS=0.5`

`GEOFS_SESSION_ID` is an authentication secret. Put it directly into Render Environment and never commit it, post it in Discord, or paste it into ChatGPT. If it is exposed, end that GeoFS session and create a new one.

The response cache is RAM-conscious: contacts expire after 30 seconds and only compact player state is retained. Chat-message content is ignored and not stored.

A successful radar session should show `my_id_assigned=true`. HTTP 200 alone does **not** mean the client has joined GeoFS multiplayer.

## Radar map
`/radar` uses satellite imagery by default with optional OpenStreetMap, explicit land/coast borders, territorial-sea overlays, zoom-dependent ICAO airport labels, and live virtual aircraft markers generated from the GeoFS `users` response.

## Security and limitations
- SQLite on Render Free is ephemeral and may disappear on restart or redeployment.
- Member/message-content intents default off unless explicitly configured.
- Automod is opt-in.
- Headless GeoFS collection is experimental until a valid live session returns users.
- A received callsign is not authenticated identity proof.
- SENTRY distinguishes manual/assessed intelligence from verified live observations.
- The GMRP Code remains authoritative; SENTRY does not validate combat.
- Render free hosting and external uptime checks do not guarantee continuous uptime.

## Local
`python -m pip install -r requirements.txt`

Set `DISCORD_BOT_TOKEN`, then run `python bot.py`.

Tests: `python -m unittest discover -s tests -v`.
