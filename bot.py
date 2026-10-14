"""RAF SENTRY — RAM-conscious Discord command centre + Render health endpoint."""
import asyncio
import logging
import os
from aiohttp import web
import discord
from discord import app_commands
from discord.ext import commands
from sentry.engine import respond
from sentry.registry import classify_callsign
from sentry.storage import Store
from sentry.headless_probe import headless_probe
from sentry.radar_web import radar_api, radar_page

logging.basicConfig(level=logging.INFO)
TOKEN=os.getenv("DISCORD_BOT_TOKEN")
if not TOKEN: raise SystemExit("Set DISCORD_BOT_TOKEN in Render Environment (never in GitHub).")

intents=discord.Intents.default()
intents.members=os.getenv("SENTRY_MEMBERS_INTENT","false").lower()=="true"
intents.message_content=os.getenv("SENTRY_MESSAGE_CONTENT_INTENT","false").lower()=="true"
bot=commands.Bot(command_prefix="!sentry-",intents=intents,max_messages=100)
store=Store(os.getenv("SENTRY_DB_PATH","./sentry.sqlite3"))


def _radar_live(geo):
    return geo.get("map_state") == "connected" or geo.get("state") in {"connected", "global_map_connected"}


async def health(request):
    geo=headless_probe.status()
    return web.json_response({
        "service":"RAF SENTRY",
        "discord_connected":bot.is_ready(),
        "discord_guilds":len(bot.guilds),
        "discord_latency_ms":round(bot.latency*1000,1) if bot.is_ready() else None,
        "discord_modules":["core","moderation","intelligence","automod","global_radar","operations","training","patrols","weather","watchlists","territory_admin","analytics"],
        "automod":os.getenv("SENTRY_AUTOMOD","false").lower()=="true",
        "live_geofs_radar":_radar_live(geo),
        "radar_tracks":geo.get("contacts",0),
        "radar_snapshot_users":geo.get("map_user_count",geo.get("server_user_count")),
        "radar_page":"/radar",
        "radar_api":"/api/radar",
        "geofs_headless":geo,
    })
async def homepage(request): return web.Response(text="RAF SENTRY online. Status: /health | Global radar: /radar\n",content_type="text/plain")
async def run_web():
    app=web.Application(); app.router.add_get("/",homepage); app.router.add_get("/health",health); app.router.add_get("/radar",radar_page); app.router.add_get("/api/radar",radar_api)
    runner=web.AppRunner(app); await runner.setup(); port=int(os.getenv("PORT","10000")); await web.TCPSite(runner,"0.0.0.0",port).start(); logging.info("HTTP health server on %s",port); return runner

@bot.event
async def on_ready(): logging.info("SENTRY connected as %s | guilds=%s",bot.user,len(bot.guilds))

@bot.tree.command(name="sentry_help",description="Show RAF SENTRY systems")
async def sentry_help(interaction:discord.Interaction):
    embed=discord.Embed(
        title="RAF SENTRY — COMMAND CENTRE",
        colour=0x65FF88,
        description="Surveillance, Engagement & Network Tracking and Reconnaissance System\nOne bot for worldwide GeoFS radar, MRP intelligence, RAF operations, training, administration and alerts.",
    )
    embed.add_field(name="Global radar / territory",value="`/sentry_radar` `/sentry_track` `/sentry_near` `/sentry_forces` `/sentry_pilotstats` `/sentry_intrusions` `/sentry_territory` `/sentry_map` `/sentry_satellite`",inline=False)
    embed.add_field(name="Live search / proximity",value="`/sentry_search` `/sentry_search_keyword` `/sentry_pilot_near_pilot` `/sentry_pilot_near_airport` `/sentry_formation`",inline=False)
    embed.add_field(name="Pilot identity",value="`/sentry_link_geofs` `/sentry_verify_link` `/sentry_unlink_geofs` `/sentry_user_info`",inline=False)
    embed.add_field(name="RAF patrols",value="`/sentry_patrol_start` `/sentry_patrol_end` `/sentry_patrol_stats` `/sentry_patrol_leaderboard` `/sentry_patrollers`",inline=False)
    embed.add_field(name="Training",value="`/sentry_training_log` `/sentry_training_logs` `/sentry_trainer_assign` `/sentry_trainer_remove` `/sentry_trainer_stats` `/sentry_training_all` `/sentry_training_delete` `/sentry_training_clear`",inline=False)
    embed.add_field(name="GMRP records",value="`/sentry_log_kill` `/sentry_kill_logs` `/sentry_kill_leaderboard` `/sentry_reset_kills` `/sentry_events` `/sentry_gmrp`",inline=False)
    embed.add_field(name="Watch / readiness",value="`/sentry_watch_add` `/sentry_watch_remove` `/sentry_watchlist` `/sentry_loa` `/sentry_unloa` `/sentry_loa_list` `/sentry_reminder`",inline=False)
    embed.add_field(name="Aviation utilities",value="`/sentry_metar` `/sentry_taf` `/sentry_spawn_airport` `/sentry_ping`",inline=False)
    embed.add_field(name="Advanced admin / analytics",value="`/sentry_territory_add` `/sentry_territory_remove` `/sentry_territory_reload` `/sentry_callsign_change` `/sentry_intruder_leaderboard` `/sentry_risk` `/sentry_trainer_assignment`",inline=False)
    embed.add_field(name="Intelligence / staff",value="`/sentry_pilot` `/sentry_profile_set` `/sentry_event` `/sentry_note` `/sentry_notes`",inline=False)
    embed.add_field(name="Moderation",value="`/sentry_warn` `/sentry_timeout` `/sentry_kick` `/sentry_ban` `/sentry_announce` `/sentry_modhistory`",inline=False)
    embed.set_footer(text="Live GeoFS telemetry is observational. Official GMRP validation remains separate.")
    await interaction.response.send_message(embed=embed,ephemeral=True)

@bot.tree.command(name="sentry_status",description="SENTRY system status")
async def sentry_status(interaction:discord.Interaction):
    geo=headless_probe.status()
    live=_radar_live(geo)
    embed=discord.Embed(title="RAF SENTRY — SYSTEM STATUS",colour=0x65FF88 if live else 0xFFB347)
    embed.add_field(name="Discord",value=f"ONLINE · {round(bot.latency*1000)} ms",inline=True)
    embed.add_field(name="Global radar",value="LIVE" if live else str(geo.get("map_state",geo.get("state","?"))).upper(),inline=True)
    embed.add_field(name="Tracks",value=str(geo.get("contacts",0)),inline=True)
    embed.add_field(name="Snapshot users",value=str(geo.get("map_user_count",geo.get("server_user_count","?"))),inline=True)
    embed.add_field(name="Map snapshots",value=str(geo.get("map_poll_successes",0)),inline=True)
    embed.add_field(name="Automod",value="ON" if os.getenv("SENTRY_AUTOMOD","false").lower()=="true" else "OFF",inline=True)
    embed.set_footer(text="Use /sentry_satellite for detailed GeoFS feed diagnostics.")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="sentry_identify",description="Classify force tags anywhere in a callsign")
async def sentry_identify(interaction:discord.Interaction,callsign:str):
    d=classify_callsign(callsign); await interaction.response.send_message(f"**{discord.utils.escape_markdown(callsign[:64])}** — {d['name']} ({d['tag'] or 'no recognised tag'}); {d['status']}. Tag classification only; identity/activity not independently verified.")

@bot.tree.command(name="sentry_contact",description="Manually record an encounter")
@app_commands.checks.has_permissions(manage_guild=True)
async def sentry_contact(interaction:discord.Interaction,callsign:str):
    if not interaction.guild_id or not callsign.strip() or len(callsign)>64: return await interaction.response.send_message("Invalid callsign/server context.",ephemeral=True)
    n=store.record(interaction.guild_id,callsign); await interaction.response.send_message("**MANUALLY RECORDED — NOT VERIFIED RADAR**\n"+respond("incursion",callsign=callsign,visits=n))

@bot.tree.command(name="sentry_history",description="View manually recorded encounter count")
async def sentry_history(interaction:discord.Interaction,callsign:str):
    if not interaction.guild_id:return await interaction.response.send_message("Server only.",ephemeral=True)
    await interaction.response.send_message(f"Manual records for **{discord.utils.escape_markdown(callsign[:64])}**: {store.count(interaction.guild_id,callsign)}. Not radar verified.")

@bot.tree.command(name="sentry_scramble",description="Issue a manual roleplay scramble alert")
@app_commands.checks.has_permissions(manage_guild=True)
async def sentry_scramble(interaction:discord.Interaction,callsign:str): await interaction.response.send_message("**MANUAL ROLEPLAY ALERT — NOT LIVE RADAR**\n"+respond("scramble",callsign=callsign),allowed_mentions=discord.AllowedMentions.none())

@bot.tree.error
async def on_app_command_error(interaction,error):
    logging.warning("Command error: %s",error)
    msg="SENTRY refuses: insufficient staff permission." if isinstance(error,(app_commands.MissingPermissions,app_commands.CheckFailure)) else "SENTRY command failed; staff should check the logs."
    if interaction.response.is_done(): await interaction.followup.send(msg,ephemeral=True)
    else: await interaction.response.send_message(msg,ephemeral=True)

@bot.event
async def setup_hook():
    for extension in ("sentry.moderation","sentry.intelligence","sentry.automod","sentry.radar","sentry.operations","sentry.admin_ops"):
        await bot.load_extension(extension)
    await bot.tree.sync()

async def main():
    runner=await run_web()
    await headless_probe.start()
    try: await bot.start(TOKEN)
    finally:
        await headless_probe.stop()
        await runner.cleanup()
if __name__=="__main__": asyncio.run(main())
