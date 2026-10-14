# RAF SENTRY

RAF SENTRY is a Discord + web command centre for GeoFS/GMRP operations. It combines a worldwide GeoFS traffic picture, RAF territory monitoring, automatic roleplay scramble alerts, RAF roster verification, patrol/training/admin workflows, and a public browser radar.

## Public endpoints

- `/` — service index
- `/health` — detailed health and diagnostics
- `/ready` — public readiness gate (`200` when core systems are ready, `503` otherwise)
- `/radar` — browser world radar
- `/api/radar` — live radar JSON
- `/api/territory` — configured RAF geofence GeoJSON + coverage metadata

Production URL: `https://raf-sentry.onrender.com`

## Production deployment

1. Deploy this repository as a Docker web service.
2. Set `DISCORD_BOT_TOKEN` as a secret.
3. Set `GEOFS_HEADLESS_ENABLED=true`.
4. Set `GEOFS_MULTIPLAYER_URL=https://mps.geo-fs.com/update?l=4`.
5. Set `SENTRY_ALERT_CHANNEL_ID` to the RAF alert channel.
6. Set `SENTRY_PRIMARY_GUILD_ID` to the RAF Discord server ID.
7. Set the GeoFS dedicated-account credentials only in the host environment if you keep the optional `/update` diagnostic enabled.
8. Set the health check to `/ready` for a strict deployment gate, or `/health` for diagnostics.
9. Use a persistent mounted database path for `SENTRY_DB_PATH` if you need roster/training/history data to survive redeploys.
10. Add `CARTO_BASEMAPS_API_KEY` for the tactical raster basemap and restrict the key to the SENTRY domain where possible.

Never commit Discord tokens, GeoFS session IDs, or other secrets.

## RAF roster verification

A callsign containing `[UK]` is only a claimed tag. RAF roster verification is staff-controlled and based on the GeoFS account ID.

- `/raf_register` — pilot submits their GeoFS ID for approval
- `/raf_approve` — RAF staff approve a pending request
- `/raf_add` — RAF staff directly add/verify a pilot ID
- `/raf_remove` — remove a pilot from the RAF roster
- `/raf_lookup` — inspect a roster entry
- `/raf_roster` — list verified RAF pilots
- `/raf_pending` — staff view pending requests

`ROSTER_VERIFIED` means RAF staff confirmed that GeoFS ID belongs on the RAF roster. It is not independent proof of real-world identity.

Live radar classification is wired to this roster: a `[UK]` callsign without a roster-verified GeoFS ID remains a recognised UK claim, while verified RAF accounts are rendered/filtered as RAF traffic.

## Radar and intelligence

Important commands include:

- `/sentry_radar`, `/sentry_track`, `/sentry_near`, `/sentry_forces`, `/sentry_satellite`, `/sentry_map`
- `/sentry_pilotstats`, `/sentry_intrusions`, `/sentry_territory`
- `/sentry_search`, `/sentry_search_keyword`, `/sentry_pilot_near_pilot`, `/sentry_pilot_near_airport`, `/sentry_formation`
- `/sentry_watch_add`, `/sentry_watch_remove`, `/sentry_watchlist`
- `/sentry_patrol_start`, `/sentry_patrol_end`, `/sentry_patrol_stats`, `/sentry_patrol_leaderboard`, `/sentry_patrollers`
- `/sentry_training_log`, `/sentry_training_logs`, `/sentry_trainer_assign`, `/sentry_trainer_remove`, `/sentry_trainer_stats`
- `/sentry_metar`, `/sentry_taf`, `/sentry_spawn_airport`

Run `/sentry_help` in Discord for the complete command-centre index.

## Territory monitoring

The geofence engine supports Natural Earth country geometry and arbitrary custom polygons from `data/mrp_territories.json`.

Current map version: `GMRP-11-10-2026`.

The supplied GMRP territory image has now been digitised directly. SENTRY isolates the exact `[UK] United Kingdom` map colour, uses a fitted Robinson projection to reverse-project those raster regions into geographic coordinates, and stores the result as **44 geofence polygons / 394 vertices**. That captures the RAF-coloured mainland, island, overseas and split-map regions shown by the supplied raster instead of assuming only whole countries.

`/api/territory` reports `RASTER_DIGITISED_FULL_RAF_COLOR` and exposes the actual polygons used by SENTRY. Boundaries are approximate to the source-map resolution, so they are suitable for GMRP roleplay alerts but are not survey-grade borders.

Staff can temporarily add/remove whole-country monitoring sectors using the territory admin commands. Runtime overrides are stored in the SENTRY database.

## GeoFS traffic source

The broad world radar is sourced from GeoFS's `/map` multiplayer snapshot on a deliberately slow cadence. The old `/update` path is retained only as a local-session diagnostic and is suspended automatically when GeoFS does not assign the detached client.

The radar stores compact game telemetry only: GeoFS account/session IDs exposed by the multiplayer feed, callsign, aircraft ID, position, altitude/heading, state fields, source and timestamps. SENTRY does not attempt to collect IP addresses, device information, private account data, or real-world identity.

## Persistence

SQLite is used by default. On normal Render Free filesystem storage, `./sentry.sqlite3` is ephemeral and can disappear on redeploy/restart. Live radar still works, but roster, training, patrol, watchlist and historical intelligence records are not durable unless `SENTRY_DB_PATH` points to persistent storage.

`/health` reports `persistent_database_configured` so this is visible operationally.

## Security / release hardening

- Docker runs as an unprivileged user.
- HTTP responses include baseline security headers.
- `/ready` provides a strict readiness check.
- Discord permissions guard staff/admin commands.
- RAF roster verification is separate from callsign tags and is used by live radar classification.
- Session secrets are never exposed by health endpoints.
- GeoFS collection is read-only for the global `/map` radar.
- Automated territory alerts are roleplay observations, not combat validation or engagement authority.
- GMRP outcome records retain `OBSERVED`, `ASSESSED`, and `OFFICIALLY_VALIDATED` provenance.

## CI / tests

Every push and pull request runs GitHub Actions:

```bash
python -m compileall -q bot.py sentry tests
python -m unittest discover -s tests -v
```

Local setup:

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python bot.py
```

## Public release checklist

Before announcing the bot publicly, confirm:

- `/ready` returns HTTP 200
- `/health` shows `discord_connected: true`
- `/health` shows `live_geofs_radar: true`
- `/api/radar` contains current contacts
- `/api/territory` reports `RASTER_DIGITISED_FULL_RAF_COLOR`
- the RAF alert channel is configured
- `SENTRY_PRIMARY_GUILD_ID` is set
- long-term storage is persistent if you need durable records
- the latest GitHub Actions CI run passes
- exposed Discord/GeoFS/CARTO credentials have been rotated and restricted as appropriate
