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

async def health(request):
    geo=headless_probe.status()
    return web.json_response({
        "service":"RAF SENTRY",
        "discord_connected":bot.is_ready(),
        "discord_modules":["core","moderation","intelligence","automod","radar"],
        "automod":os.getenv("SENTRY_AUTOMOD","false").lower()=="true",
        "live_geofs_radar":geo["state"]=="connected",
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
    await interaction.response.send_message("**RAF SENTRY — Surveillance, Engagement & Network Tracking and Reconnaissance System**\nCore: `/sentry_status` `/sentry_identify` `/sentry_contact` `/sentry_history` `/sentry_scramble`\nRadar: `/sentry_satellite` `/sentry_radar` `/sentry_track` plus web `/radar`\nIntelligence: `/sentry_pilot` `/sentry_events` `/sentry_gmrp`\nStaff intelligence: `/sentry_profile_set` `/sentry_event` `/sentry_note` `/sentry_notes`\nModeration: `/sentry_warn` `/sentry_timeout` `/sentry_kick` `/sentry_ban` `/sentry_announce` `/sentry_modhistory`\nGeoFS headless collection is experimental and only maps contacts actually delivered to SENTRY.",ephemeral=True)

@bot.tree.command(name="sentry_status",description="SENTRY system status")
async def sentry_status(interaction:discord.Interaction): await interaction.response.send_message(respond("status"))

@bot.tree.command(name="sentry_identify",description="Classify a callsign tag")
async def sentry_identify(interaction:discord.Interaction,callsign:str):
    d=classify_callsign(callsign); await interaction.response.send_message(f"**{discord.utils.escape_markdown(callsign[:64])}** — {d['name']} ({d['tag']}); {d['status']}. Tag classification only; identity/activity not independently verified.")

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
    for extension in ("sentry.moderation","sentry.intelligence","sentry.automod","sentry.radar"):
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
