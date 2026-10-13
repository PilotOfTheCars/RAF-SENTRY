"""RAF SENTRY v0.1 — Discord bot with Render HTTP health endpoint."""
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

logging.basicConfig(level=logging.INFO)
TOKEN = os.getenv("DISCORD_BOT_TOKEN")
if not TOKEN:
    raise SystemExit("Set DISCORD_BOT_TOKEN in Render Environment (never in GitHub).")

intents = discord.Intents.default()
intents.members = os.getenv("SENTRY_MEMBERS_INTENT", "false").lower() == "true"
intents.message_content = os.getenv("SENTRY_MESSAGE_CONTENT_INTENT", "false").lower() == "true"
bot = commands.Bot(command_prefix="!sentry-", intents=intents)
store = Store(os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3"))


async def health(request):
    return web.json_response({"service": "RAF SENTRY", "discord_connected": bot.is_ready(), "live_geofs_radar": False})


async def homepage(request):
    return web.Response(text="RAF SENTRY online. Status: /health\n", content_type="text/plain")


async def run_web():
    app = web.Application()
    app.router.add_get("/", homepage)
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", "10000"))
    await web.TCPSite(runner, host="0.0.0.0", port=port).start()
    logging.info("Health HTTP server listening on port %s", port)
    return runner


@bot.event
async def on_ready():
    logging.info("SENTRY connected as %s", bot.user)


@bot.tree.command(name="sentry_help", description="Show RAF SENTRY commands")
async def sentry_help(interaction: discord.Interaction):
    await interaction.response.send_message(
        "**RAF SENTRY v0.1** — /sentry_status, /sentry_identify, /sentry_contact, "
        "/sentry_history, /sentry_scramble. No live GeoFS data yet. "
        "Contact records are manual reports, NOT radar observations.", ephemeral=True)


@bot.tree.command(name="sentry_status", description="SENTRY system status")
async def sentry_status(interaction: discord.Interaction):
    await interaction.response.send_message(respond("status"))


@bot.tree.command(name="sentry_identify", description="Classify a callsign tag")
@app_commands.describe(callsign="e.g. PLAAF-21 or [U]-47")
async def sentry_identify(interaction: discord.Interaction, callsign: str):
    data = classify_callsign(callsign)
    await interaction.response.send_message(
        f"**{discord.utils.escape_markdown(callsign[:64])}** — "
        f"{data['name']} ({data['tag']}); {data['status']}. "
        "Tag-based classification only; identity and activity not independently verified.")


@bot.tree.command(name="sentry_contact", description="Manually record an encounter (RAF officers only)")
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.describe(callsign="In-game callsign; manual record, not verified radar data")
async def sentry_contact(interaction: discord.Interaction, callsign: str):
    if not interaction.guild_id or not callsign.strip() or len(callsign) > 64:
        await interaction.response.send_message("Invalid callsign or server context.", ephemeral=True)
        return
    count = store.record(interaction.guild_id, callsign)
    await interaction.response.send_message("**MANUALLY RECORDED — NOT VERIFIED RADAR**\n" + respond("incursion", callsign=callsign, visits=count))


@bot.tree.command(name="sentry_history", description="View manually recorded encounter count")
async def sentry_history(interaction: discord.Interaction, callsign: str):
    if not interaction.guild_id:
        return await interaction.response.send_message("Server only.", ephemeral=True)
    count = store.count(interaction.guild_id, callsign)
    await interaction.response.send_message(f"Manual records for **{discord.utils.escape_markdown(callsign[:64])}**: {count} encounter(s). Not radar verified.")


@bot.tree.command(name="sentry_scramble", description="Issue a simulated scramble announcement (RAF officers only)")
@app_commands.checks.has_permissions(manage_guild=True)
async def sentry_scramble(interaction: discord.Interaction, callsign: str):
    await interaction.response.send_message("**MANUAL ROLEPLAY ALERT — NOT LIVE RADAR**\n" + respond("scramble", callsign=callsign), allowed_mentions=discord.AllowedMentions.none())


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    logging.warning("Command error: %s", error)
    msg = "You need Manage Server permission for that command." if isinstance(error, app_commands.MissingPermissions) else "Command failed; check SENTRY logs."
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


@bot.event
async def setup_hook():
    await bot.load_extension("sentry.moderation")
    await bot.tree.sync()


async def main():
    runner = await run_web()
    try:
        await bot.start(TOKEN)
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
