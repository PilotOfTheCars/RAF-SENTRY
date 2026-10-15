"""RAF SENTRY — public Discord command centre + live GeoFS radar service."""
import asyncio
import logging
import os
from pathlib import Path

from aiohttp import web
import discord
from discord import app_commands
from discord.ext import commands

from sentry.engine import respond
from sentry.registry import classify_callsign
from sentry.storage import Store
from sentry.headless_probe import headless_probe
from sentry.radar_web import radar_api, radar_page
from sentry.territory import territory_engine
from sentry.live_routes import live_routes

logging.basicConfig(level=os.getenv("SENTRY_LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("raf-sentry")

TOKEN = os.getenv("DISCORD_BOT_TOKEN")
if not TOKEN:
    raise SystemExit("Set DISCORD_BOT_TOKEN in Render Environment (never in GitHub).")

DB_PATH = os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3")
PUBLIC_URL = os.getenv("SENTRY_PUBLIC_URL", "https://raf-sentry.onrender.com").rstrip("/")
ALERT_CHANNEL_ID = int(os.getenv("SENTRY_ALERT_CHANNEL_ID", "0") or 0)

intents = discord.Intents.default()
intents.members = os.getenv("SENTRY_MEMBERS_INTENT", "false").lower() == "true"
intents.message_content = os.getenv("SENTRY_MESSAGE_CONTENT_INTENT", "false").lower() == "true"
bot = commands.Bot(command_prefix="!sentry-", intents=intents, max_messages=100)
store = Store(DB_PATH)


def _radar_live(geo):
    return geo.get("map_state") == "connected" or geo.get("state") in {"connected", "global_map_connected"}


def _persistent_db_configured():
    path = Path(DB_PATH)
    # Render's repository/workdir filesystem is ephemeral. Absolute mount paths
    # (or another deployment's persistent path) are treated as intentionally persistent.
    return path.is_absolute() and str(path) not in {"/app/sentry.sqlite3", "/tmp/sentry.sqlite3"}


def _readiness():
    geo = headless_probe.status()
    checks = {
        "discord": bot.is_ready(),
        "global_radar": _radar_live(geo),
        "territory_engine": territory_engine.ready,
        "alert_channel_configured": bool(ALERT_CHANNEL_ID),
    }
    required = ("discord", "global_radar", "territory_engine")
    return all(checks[name] for name in required), checks, geo


@web.middleware
async def security_headers(request, handler):
    response = await handler(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-site")
    return response


async def health(request):
    geo = headless_probe.status()
    ready, checks, _ = _readiness()
    payload = {
        "service": "RAF SENTRY",
        "ready": ready,
        "discord_connected": bot.is_ready(),
        "discord_guilds": len(bot.guilds),
        "discord_latency_ms": round(bot.latency * 1000, 1) if bot.is_ready() else None,
        "discord_modules": [
            "core", "moderation", "intelligence", "automod", "global_radar",
            "operations", "training", "patrols", "weather", "watchlists",
            "territory_admin", "analytics", "raf_roster", "raf_identity",
        ],
        "automod": os.getenv("SENTRY_AUTOMOD", "false").lower() == "true",
        "live_geofs_radar": _radar_live(geo),
        "radar_tracks": geo.get("contacts", 0),
        "radar_snapshot_users": geo.get("map_user_count", geo.get("server_user_count")),
        "radar_page": "/radar",
        "radar_api": "/api/radar",
        "territory_api": "/api/territory",
        "territory_ready": territory_engine.ready,
        "territory_map_version": territory_engine.version,
        "territory_coverage_status": territory_engine.coverage_status,
        "alert_channel_configured": bool(ALERT_CHANNEL_ID),
        "persistent_database_configured": _persistent_db_configured(),
        "readiness_checks": checks,
        "geofs_headless": geo,
    }
    response = web.json_response(payload)
    response.headers["Cache-Control"] = "no-store"
    return response


async def ready(request):
    ok, checks, geo = _readiness()
    response = web.json_response({
        "service": "RAF SENTRY",
        "ready": ok,
        "checks": checks,
        "tracks": geo.get("contacts", 0),
        "territory_map_version": territory_engine.version,
        "territory_coverage_status": territory_engine.coverage_status,
        "persistent_database_configured": _persistent_db_configured(),
    }, status=200 if ok else 503)
    response.headers["Cache-Control"] = "no-store"
    return response


async def territory_api(request):
    if not territory_engine.ready:
        return web.json_response({"ready": False, "error": territory_engine.last_error or "territory engine not loaded"}, status=503)
    response = web.json_response(territory_engine.geojson())
    response.headers["Cache-Control"] = "public, max-age=300"
    return response


async def homepage(request):
    return web.json_response({
        "service": "RAF SENTRY",
        "status": "/health",
        "ready": "/ready",
        "radar": "/radar",
        "radar_api": "/api/radar",
        "territory_api": "/api/territory",
    })



async def route_api(request):
    ident = request.match_info["track_id"]
    # Only publish a route for a currently observed session, not an old ID.
    current = next((c for c in headless_probe.contacts.values()
                    if str(c.get("id")) == ident), None)
    if current is None:
        return web.json_response({"error": "Track not currently observed"}, status=404)
    from sentry.raf_identity import verified_radar_payload
    verified_radar_payload()  # refresh the shared, bounded trail buffer
    points = live_routes.get(ident)
    return web.json_response({
        "track_id": ident, "callsign": str(current.get("callsign") or "UNKNOWN")[:64],
        "account_id": current.get("account_id"), "points": points,
        "retention_minutes": 15, "route_type": "OBSERVED_TRAIL",
        "destination": None, "departure": None,
        "note": "Recent observed points, not a filed flight plan. Feed coverage may be incomplete.",
    }, headers={"Cache-Control": "no-store"})


@bot.tree.command(name="sentry_route", description="Show recent observed route for a live GeoFS ID or callsign")
async def sentry_route(interaction: discord.Interaction, query: str):
    from sentry.raf_identity import verified_radar_payload
    verified_radar_payload()
    q = query.strip().upper()
    candidates = [c for c in headless_probe.contacts.values()
                  if q in {str(c.get("id") or "").upper(), str(c.get("account_id") or "").upper()}
                  or q in str(c.get("callsign") or "").upper()]
    if not candidates:
        return await interaction.response.send_message("No currently observed GeoFS track matches that query.", ephemeral=True)
    c = candidates[0]
    ident = str(c.get("id"))
    pts = live_routes.get(ident)
    e = discord.Embed(title="SENTRY — OBSERVED FLIGHT ROUTE", colour=0x61C8FF,
        description="Recent observed route, not a confirmed flight plan or destination.")
    e.add_field(name="Callsign", value=discord.utils.escape_markdown(str(c.get("callsign") or "UNKNOWN")[:64]))
    e.add_field(name="GeoFS ID", value="`" + str(c.get("account_id") or "unavailable")[:64] + "`")
    e.add_field(name="Recorded positions", value=str(len(pts)))
    if pts:
        e.add_field(name="First observed", value=f"{pts[0]['lat']:.4f}, {pts[0]['lon']:.4f}", inline=False)
        e.add_field(name="Latest observed", value=f"{pts[-1]['lat']:.4f}, {pts[-1]['lon']:.4f}", inline=False)
    e.add_field(name="Visual route", value=f"{PUBLIC_URL}/radar?track={ident}", inline=False)
    e.set_footer(text="15-minute rolling history · incomplete feed coverage possible")
    await interaction.response.send_message(embed=e, ephemeral=True)

async def run_web():
    app = web.Application(middlewares=[security_headers])
    app.router.add_get("/", homepage)
    app.router.add_get("/health", health)
    app.router.add_get("/ready", ready)
    app.router.add_get("/radar", radar_page)
    app.router.add_get("/api/radar", radar_api)
    app.router.add_get("/api/route/{track_id}", route_api)
    app.router.add_get("/api/territory", territory_api)
    runner = web.AppRunner(app, access_log=log)
    await runner.setup()
    port = int(os.getenv("PORT", "10000"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    log.info("HTTP service listening on %s", port)
    return runner


@bot.event
async def on_ready():
    log.info("SENTRY connected as %s | guilds=%s", bot.user, len(bot.guilds))


@bot.tree.command(name="sentry_help", description="Show RAF SENTRY systems")
async def sentry_help(interaction: discord.Interaction):
    embed = discord.Embed(
        title="RAF SENTRY — COMMAND CENTRE",
        colour=0x65FF88,
        description="Surveillance, Engagement & Network Tracking and Reconnaissance System\nOne bot for worldwide GeoFS radar, MRP intelligence, RAF operations, training, administration and alerts.",
    )
    embed.add_field(name="Global radar / territory", value="`/sentry_radar` `/sentry_track` `/sentry_near` `/sentry_forces` `/sentry_pilotstats` `/sentry_intrusions` `/sentry_territory` `/sentry_map` `/sentry_satellite`", inline=False)
    embed.add_field(name="RAF roster verification", value="`/raf_register` `/raf_approve` `/raf_add` `/raf_remove` `/raf_lookup` `/raf_roster` `/raf_pending`", inline=False)
    embed.add_field(name="Live search / proximity", value="`/sentry_search` `/sentry_search_keyword` `/sentry_pilot_near_pilot` `/sentry_pilot_near_airport` `/sentry_formation`", inline=False)
    embed.add_field(name="Pilot identity", value="`/sentry_link_geofs` `/sentry_verify_link` `/sentry_unlink_geofs` `/sentry_user_info`", inline=False)
    embed.add_field(name="RAF patrols", value="`/sentry_patrol_start` `/sentry_patrol_end` `/sentry_patrol_stats` `/sentry_patrol_leaderboard` `/sentry_patrollers`", inline=False)
    embed.add_field(name="Training", value="`/sentry_training_log` `/sentry_training_logs` `/sentry_trainer_assign` `/sentry_trainer_remove` `/sentry_trainer_stats` `/sentry_training_all` `/sentry_training_delete` `/sentry_training_clear`", inline=False)
    embed.add_field(name="GMRP records", value="`/sentry_log_kill` `/sentry_kill_logs` `/sentry_kill_leaderboard` `/sentry_reset_kills` `/sentry_events` `/sentry_gmrp`", inline=False)
    embed.add_field(name="Watch / readiness", value="`/sentry_watch_add` `/sentry_watch_remove` `/sentry_watchlist` `/sentry_loa` `/sentry_unloa` `/sentry_loa_list` `/sentry_reminder`", inline=False)
    embed.add_field(name="Aviation utilities", value="`/sentry_metar` `/sentry_taf` `/sentry_spawn_airport` `/sentry_ping`", inline=False)
    embed.add_field(name="Advanced admin / analytics", value="`/sentry_territory_add` `/sentry_territory_remove` `/sentry_territory_reload` `/sentry_callsign_change` `/sentry_intruder_leaderboard` `/sentry_risk` `/sentry_trainer_assignment`", inline=False)
    embed.add_field(name="Intelligence / staff", value="`/sentry_pilot` `/sentry_profile_set` `/sentry_event` `/sentry_note` `/sentry_notes`", inline=False)
    embed.add_field(name="Moderation", value="`/sentry_warn` `/sentry_timeout` `/sentry_kick` `/sentry_ban` `/sentry_announce` `/sentry_modhistory`", inline=False)
    embed.set_footer(text="Live GeoFS telemetry is observational. RAF roster verification is staff-controlled. Official GMRP validation remains separate.")
    await interaction.response.send_message(embed=embed, ephemeral=True)


@bot.tree.command(name="sentry_status", description="SENTRY system status")
async def sentry_status(interaction: discord.Interaction):
    geo = headless_probe.status()
    live = _radar_live(geo)
    embed = discord.Embed(title="RAF SENTRY — SYSTEM STATUS", colour=0x65FF88 if live else 0xFFB347)
    embed.add_field(name="Discord", value=f"ONLINE · {round(bot.latency * 1000)} ms", inline=True)
    embed.add_field(name="Global radar", value="LIVE" if live else str(geo.get("map_state", geo.get("state", "?"))).upper(), inline=True)
    embed.add_field(name="Tracks", value=str(geo.get("contacts", 0)), inline=True)
    embed.add_field(name="Snapshot users", value=str(geo.get("map_user_count", geo.get("server_user_count", "?"))), inline=True)
    embed.add_field(name="Territory", value="READY" if territory_engine.ready else "DEGRADED", inline=True)
    embed.add_field(name="Coverage", value=territory_engine.coverage_status, inline=True)
    embed.add_field(name="Alert channel", value="CONFIGURED" if ALERT_CHANNEL_ID else "NOT SET", inline=True)
    embed.add_field(name="History DB", value="PERSISTENT" if _persistent_db_configured() else "EPHEMERAL", inline=True)
    embed.set_footer(text="Use /sentry_satellite for GeoFS diagnostics and /ready for public-service readiness.")
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="sentry_identify", description="Classify force tags anywhere in a callsign")
async def sentry_identify(interaction: discord.Interaction, callsign: str):
    d = classify_callsign(callsign)
    await interaction.response.send_message(f"**{discord.utils.escape_markdown(callsign[:64])}** — {d['name']} ({d['tag'] or 'no recognised tag'}); {d['status']}. Tag classification only; identity/activity not independently verified.")


@bot.tree.command(name="sentry_contact", description="Manually record an encounter")
@app_commands.checks.has_permissions(manage_guild=True)
async def sentry_contact(interaction: discord.Interaction, callsign: str):
    if not interaction.guild_id or not callsign.strip() or len(callsign) > 64:
        return await interaction.response.send_message("Invalid callsign/server context.", ephemeral=True)
    n = store.record(interaction.guild_id, callsign)
    await interaction.response.send_message("**MANUALLY RECORDED — NOT VERIFIED RADAR**\n" + respond("incursion", callsign=callsign, visits=n))


@bot.tree.command(name="sentry_history", description="View manually recorded encounter count")
async def sentry_history(interaction: discord.Interaction, callsign: str):
    if not interaction.guild_id:
        return await interaction.response.send_message("Server only.", ephemeral=True)
    await interaction.response.send_message(f"Manual records for **{discord.utils.escape_markdown(callsign[:64])}**: {store.count(interaction.guild_id, callsign)}. Not radar verified.")


@bot.tree.command(name="sentry_scramble", description="Issue a manual roleplay scramble alert")
@app_commands.checks.has_permissions(manage_guild=True)
async def sentry_scramble(interaction: discord.Interaction, callsign: str):
    await interaction.response.send_message("**MANUAL ROLEPLAY ALERT — NOT LIVE RADAR**\n" + respond("scramble", callsign=callsign), allowed_mentions=discord.AllowedMentions.none())


@bot.tree.error
async def on_app_command_error(interaction, error):
    log.warning("Command error: %s", error)
    msg = "SENTRY refuses: insufficient staff permission." if isinstance(error, (app_commands.MissingPermissions, app_commands.CheckFailure)) else "SENTRY command failed; staff should check the logs."
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


@bot.event
async def setup_hook():
    extensions = (
        "sentry.moderation", "sentry.intelligence", "sentry.automod", "sentry.radar",
        "sentry.operations", "sentry.admin_ops", "sentry.force_registry", "sentry.raf_identity",
    )
    for extension in extensions:
        try:
            await bot.load_extension(extension)
            log.info("Loaded extension %s", extension)
        except Exception:
            log.exception("Failed to load extension %s", extension)
            raise
    synced = await bot.tree.sync()
    log.info("Synced %s global slash command(s)", len(synced))


async def main():
    runner = await run_web()
    await headless_probe.start()
    try:
        await bot.start(TOKEN)
    finally:
        await headless_probe.stop()
        store.db.close()
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
