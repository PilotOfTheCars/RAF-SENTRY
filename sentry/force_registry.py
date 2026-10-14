"""Staff-maintained GeoFS force roster. Registration is not proof of account ownership."""
import os
import sqlite3
from pathlib import Path
import discord
from discord import app_commands
from discord.ext import commands

DB_PATH = os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3")
FORCE = os.getenv("SENTRY_FORCE_TAG", "UK").strip().upper()

class ForceRegistry(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(DB_PATH, timeout=10)
        self.db.execute("""CREATE TABLE IF NOT EXISTS force_roster (
            guild_id INTEGER NOT NULL, geofs_id TEXT NOT NULL,
            force_tag TEXT NOT NULL, discord_id INTEGER,
            callsign TEXT, registered_by INTEGER NOT NULL,
            registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(guild_id, geofs_id))""")
        self.db.commit()

    def cog_unload(self):
        self.db.close()

    @app_commands.command(name="sentry_force_add", description="Staff: register a GeoFS ID on the force roster")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def add(self, interaction: discord.Interaction, geofs_id: str, member: discord.Member, callsign: str = ""):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        geofs_id = geofs_id.strip()
        if not geofs_id.isdigit() or len(geofs_id) > 24:
            return await interaction.response.send_message("Enter a numeric GeoFS account ID (not a session token).", ephemeral=True)
        row = self.db.execute("SELECT discord_id FROM force_roster WHERE guild_id=? AND geofs_id=?", (interaction.guild_id,geofs_id)).fetchone()
        if row and row[0] != member.id:
            return await interaction.response.send_message("That GeoFS ID is already assigned to another member. Remove it first after reviewing the conflict.", ephemeral=True)
        self.db.execute("""INSERT INTO force_roster(guild_id,geofs_id,force_tag,discord_id,callsign,registered_by)
            VALUES(?,?,?,?,?,?) ON CONFLICT(guild_id,geofs_id) DO UPDATE SET
            force_tag=excluded.force_tag,discord_id=excluded.discord_id,callsign=excluded.callsign,
            registered_by=excluded.registered_by,registered_at=CURRENT_TIMESTAMP""",
            (interaction.guild_id,geofs_id,FORCE,member.id,callsign[:64],interaction.user.id))
        self.db.commit()
        await interaction.response.send_message(
            f"**{FORCE} FORCE ROSTER — REGISTERED**\nGeoFS ID: \`{geofs_id}\`\nMember: {member.mention}\nStatus: **STAFF-CONFIRMED ROSTER ENTRY** (not independently proven account ownership).",
            allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sentry_force_remove", description="Staff: remove a GeoFS ID from the force roster")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def remove(self, interaction: discord.Interaction, geofs_id: str):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        cur=self.db.execute("DELETE FROM force_roster WHERE guild_id=? AND geofs_id=?", (interaction.guild_id,geofs_id.strip()))
        self.db.commit()
        await interaction.response.send_message("Roster entry removed." if cur.rowcount else "ID not found.",ephemeral=True)

    @app_commands.command(name="sentry_force_lookup", description="Look up a GeoFS ID on the verified force roster")
    async def lookup(self, interaction: discord.Interaction, geofs_id: str):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.",ephemeral=True)
        row=self.db.execute("SELECT force_tag,discord_id,callsign,registered_at FROM force_roster WHERE guild_id=? AND geofs_id=?",(interaction.guild_id,geofs_id.strip())).fetchone()
        if not row:
            return await interaction.response.send_message("No staff-confirmed roster entry for this ID.",ephemeral=True)
        await interaction.response.send_message(
            f"**{row[0]} — STAFF-CONFIRMED**\nGeoFS ID: \`{geofs_id.strip()}\`\nDiscord: <@{row[1]}>\nCallsign on file: {discord.utils.escape_markdown(row[2] or 'none')}\nRegistered: {row[3]} UTC\nAccount ownership not independently verified.",
            ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sentry_force_roster", description="View the staff-confirmed force roster")
    async def roster(self, interaction: discord.Interaction):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.",ephemeral=True)
        rows=self.db.execute("SELECT geofs_id,discord_id,callsign FROM force_roster WHERE guild_id=? ORDER BY registered_at DESC LIMIT 30",(interaction.guild_id,)).fetchall()
        lines=[f"\`{gid}\` · <@{did}> · {discord.utils.escape_markdown(cs or 'no callsign')}" for gid,did,cs in rows]
        await interaction.response.send_message(f"**{FORCE} FORCE ROSTER** ({len(rows)} shown)\n"+("\n".join(lines) if lines else "No entries."),ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

async def setup(bot):
    await bot.add_cog(ForceRegistry(bot))
