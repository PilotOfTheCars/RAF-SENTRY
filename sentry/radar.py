"""Discord-facing radar commands for the headless GeoFS probe."""
import os
import discord
from discord import app_commands
from discord.ext import commands

from sentry.headless_probe import headless_probe
from sentry.registry import classify_callsign


def _ft(value):
    try:
        return round(float(value) * 3.28084)
    except (TypeError, ValueError):
        return 0


def _line(contact):
    co = contact.get("co") or [0, 0, 0, 0, 0, 0]
    callsign = discord.utils.escape_markdown(str(contact.get("callsign") or "UNKNOWN")[:40])
    classification = classify_callsign(str(contact.get("callsign") or ""))
    status = classification.get("status") or classification.get("tag") or "UNKNOWN"
    heading = 0.0
    try:
        heading = float(co[3]) % 360 if len(co) > 3 else 0.0
    except (TypeError, ValueError):
        pass
    return f"`{status[:18]}` **{callsign}** | AC {contact.get('aircraft', '?')} | {_ft(co[2]):,} ft | HDG {heading:03.0f}"


class Radar(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="sentry_satellite", description="Show GeoFS headless probe status")
    async def satellite(self, interaction: discord.Interaction):
        status = headless_probe.status()
        await interaction.response.send_message(
            "**SENTRY SATELLITE — HEADLESS STATUS**\n"
            f"State: **{status['state']}**\n"
            f"Probe enabled: **{status['enabled']}**\n"
            f"Fresh contacts mapped: **{status['contacts']}**\n"
            f"GeoFS reported users: **{status['server_user_count']}**\n"
            f"SENTRY multiplayer ID assigned: **{status.get('my_id_assigned', False)}**\n"
            f"Successful polls: **{status.get('poll_successes', 0)}**\n"
            + (f"Last error: `{discord.utils.escape_markdown(str(status['last_error']))}`" if status['last_error'] else "Last error: none"),
            ephemeral=True,
        )

    @app_commands.command(name="sentry_radar", description="Show fresh GeoFS contacts currently mapped by SENTRY")
    async def radar(self, interaction: discord.Interaction):
        status = headless_probe.status()
        if status["state"] != "connected":
            return await interaction.response.send_message(
                f"SENTRY SATELLITE is not connected (`{status['state']}`). Use `/sentry_satellite` for details.",
                ephemeral=True,
            )
        rows = sorted(headless_probe.contacts.values(), key=lambda c: c.get("seen", 0), reverse=True)[:12]
        if not rows:
            return await interaction.response.send_message(
                "**SENTRY GLOBAL RADAR**\nFeed connected, but SENTRY currently has zero fresh aircraft contacts. "
                "This does not prove GeoFS itself is empty."
            )
        await interaction.response.send_message(
            f"**SENTRY GLOBAL RADAR — {status['contacts']} FRESH CONTACT(S)**\n"
            + "\n".join(_line(row) for row in rows)
            + (f"\n…and {status['contacts'] - len(rows)} more on the web map." if status['contacts'] > len(rows) else "")
            + "\n\n*Experimental headless multiplayer feed; callsigns are not authenticated identities.*"
        )

    @app_commands.command(name="sentry_track", description="Find a fresh GeoFS contact by callsign")
    async def track(self, interaction: discord.Interaction, callsign: str):
        query = callsign.strip().upper()
        if not query:
            return await interaction.response.send_message("Enter a callsign.", ephemeral=True)
        rows = [c for c in headless_probe.contacts.values() if query in str(c.get("callsign", "")).upper()]
        rows = sorted(rows, key=lambda c: c.get("seen", 0), reverse=True)[:8]
        if not rows:
            return await interaction.response.send_message("No fresh matching live contact.", ephemeral=True)
        await interaction.response.send_message("**SENTRY LIVE TRACK**\n" + "\n".join(_line(row) for row in rows))

    @app_commands.command(name="sentry_map", description="Open the SENTRY global GeoFS world map")
    async def map_link(self, interaction: discord.Interaction):
        base = os.getenv("SENTRY_PUBLIC_URL", "https://raf-sentry.onrender.com").rstrip("/")
        await interaction.response.send_message(
            f"**SENTRY GLOBAL GEOFS RADAR**\n{base}/radar\n"
            "The map displays every fresh aircraft contact currently delivered to SENTRY.",
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(Radar(bot))
