"""RAF-only GeoFS roster verification for SENTRY.

A roster verification means RAF staff confirm the GeoFS account belongs on the
RAF roster. It is deliberately separate from live callsign tag classification:
anyone can type [UK], but only a staff-approved GeoFS account ID is roster
verified.
"""
import os
import sqlite3
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

DB_PATH = os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3")
PRIMARY_GUILD_ID = int(os.getenv("SENTRY_PRIMARY_GUILD_ID", "0") or 0)
FORCE_TAG = "UK"
FORCE_NAME = "Royal Air Force"


class RAFRosterStore:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("""CREATE TABLE IF NOT EXISTS force_roster (
            guild_id INTEGER NOT NULL,
            geofs_id TEXT NOT NULL,
            force_tag TEXT NOT NULL DEFAULT 'UK',
            discord_id INTEGER,
            callsign TEXT,
            registered_by INTEGER NOT NULL,
            registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            status TEXT NOT NULL DEFAULT 'ROSTER_VERIFIED',
            requested_by INTEGER,
            notes TEXT NOT NULL DEFAULT '',
            PRIMARY KEY(guild_id, geofs_id)
        )""")
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(force_roster)")}
        for column, ddl in (
            ("status", "ALTER TABLE force_roster ADD COLUMN status TEXT NOT NULL DEFAULT 'ROSTER_VERIFIED'"),
            ("requested_by", "ALTER TABLE force_roster ADD COLUMN requested_by INTEGER"),
            ("notes", "ALTER TABLE force_roster ADD COLUMN notes TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in columns:
                self.db.execute(ddl)
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_force_roster_member ON force_roster(guild_id,discord_id,status)")
        self.db.commit()
        self._verified = set()
        self.refresh_cache()

    def refresh_cache(self):
        if PRIMARY_GUILD_ID:
            rows = self.db.execute(
                "SELECT geofs_id FROM force_roster WHERE guild_id=? AND status='ROSTER_VERIFIED'",
                (PRIMARY_GUILD_ID,),
            ).fetchall()
        else:
            rows = self.db.execute("SELECT DISTINCT geofs_id FROM force_roster WHERE status='ROSTER_VERIFIED'").fetchall()
        self._verified = {str(row[0]) for row in rows}

    def is_verified(self, geofs_id):
        return str(geofs_id or "") in self._verified

    @staticmethod
    def clean_id(value):
        value = str(value or "").strip()
        return value if value.isdigit() and 1 <= len(value) <= 24 else None

    def upsert(self, guild_id, geofs_id, member_id, callsign, actor_id, status, requested_by=None, notes=""):
        self.db.execute("""INSERT INTO force_roster(
                guild_id,geofs_id,force_tag,discord_id,callsign,registered_by,status,requested_by,notes)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(guild_id,geofs_id) DO UPDATE SET
                force_tag='UK',discord_id=excluded.discord_id,callsign=excluded.callsign,
                registered_by=excluded.registered_by,registered_at=CURRENT_TIMESTAMP,
                status=excluded.status,requested_by=excluded.requested_by,notes=excluded.notes""",
            (guild_id,geofs_id,FORCE_TAG,member_id,callsign[:64],actor_id,status,requested_by,notes[:300]))
        self.db.commit()
        self.refresh_cache()

    def remove(self, guild_id, geofs_id):
        cur = self.db.execute("DELETE FROM force_roster WHERE guild_id=? AND geofs_id=?", (guild_id, geofs_id))
        self.db.commit()
        self.refresh_cache()
        return cur.rowcount


raf_registry = RAFRosterStore(DB_PATH)


def is_verified_raf(geofs_id):
    """Fast cached check used by radar/UI classification."""
    return raf_registry.is_verified(geofs_id)


class ForceRegistry(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.store = raf_registry

    @app_commands.command(name="raf_register", description="Submit your GeoFS account ID for RAF roster approval")
    async def register(self, interaction: discord.Interaction, geofs_id: str, callsign: str = ""):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        gid = self.store.clean_id(geofs_id)
        if not gid:
            return await interaction.response.send_message("Enter a numeric GeoFS account ID, not a session token.", ephemeral=True)
        existing = self.store.db.execute(
            "SELECT discord_id,status FROM force_roster WHERE guild_id=? AND geofs_id=?",
            (interaction.guild_id,gid),
        ).fetchone()
        if existing and existing[1] == "ROSTER_VERIFIED":
            return await interaction.response.send_message("That GeoFS ID is already RAF roster verified.", ephemeral=True)
        if existing and existing[0] not in (None, interaction.user.id):
            return await interaction.response.send_message("That GeoFS ID is already associated with another RAF roster request. Staff must review it.", ephemeral=True)
        self.store.upsert(interaction.guild_id,gid,interaction.user.id,callsign,interaction.user.id,"PENDING",interaction.user.id)
        await interaction.response.send_message(
            f"**RAF ROSTER REQUEST SUBMITTED**\nGeoFS ID: `{gid}`\nCallsign: {discord.utils.escape_markdown(callsign or 'not supplied')}\nStatus: **PENDING STAFF APPROVAL**",
            ephemeral=True,
        )

    @app_commands.command(name="raf_approve", description="RAF staff: approve a pending GeoFS roster request")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def approve(self, interaction: discord.Interaction, member: discord.Member):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        row = self.store.db.execute(
            "SELECT geofs_id,callsign FROM force_roster WHERE guild_id=? AND discord_id=? AND status='PENDING' ORDER BY registered_at DESC LIMIT 1",
            (interaction.guild_id,member.id),
        ).fetchone()
        if not row:
            return await interaction.response.send_message("No pending RAF roster request for that member.", ephemeral=True)
        self.store.upsert(interaction.guild_id,row[0],member.id,row[1] or "",interaction.user.id,"ROSTER_VERIFIED",member.id)
        await interaction.response.send_message(
            f"**RAF ROSTER VERIFIED**\nGeoFS ID: `{row[0]}`\nMember: {member.mention}",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="raf_add", description="RAF staff: directly roster-verify a GeoFS account ID")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def add(self, interaction: discord.Interaction, geofs_id: str, member: discord.Member, callsign: str = "", notes: str = ""):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        gid = self.store.clean_id(geofs_id)
        if not gid:
            return await interaction.response.send_message("Enter a numeric GeoFS account ID, not a session token.", ephemeral=True)
        conflict = self.store.db.execute(
            "SELECT discord_id,status FROM force_roster WHERE guild_id=? AND geofs_id=?",
            (interaction.guild_id,gid),
        ).fetchone()
        if conflict and conflict[0] not in (None,member.id):
            return await interaction.response.send_message("That GeoFS ID is already assigned to another member. Review/remove the existing entry first.", ephemeral=True)
        self.store.upsert(interaction.guild_id,gid,member.id,callsign,interaction.user.id,"ROSTER_VERIFIED",member.id,notes)
        await interaction.response.send_message(
            f"**RAF ROSTER VERIFIED**\nGeoFS ID: `{gid}`\nMember: {member.mention}\nCallsign on file: {discord.utils.escape_markdown(callsign or 'none')}",
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="raf_remove", description="RAF staff: remove a GeoFS account from the RAF roster")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def remove(self, interaction: discord.Interaction, geofs_id: str):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        count = self.store.remove(interaction.guild_id, str(geofs_id).strip())
        await interaction.response.send_message("RAF roster entry removed." if count else "GeoFS ID not found.", ephemeral=True)

    @app_commands.command(name="raf_lookup", description="Look up a GeoFS account on the RAF roster")
    async def lookup(self, interaction: discord.Interaction, geofs_id: str):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        row = self.store.db.execute(
            "SELECT discord_id,callsign,status,registered_at,registered_by,notes FROM force_roster WHERE guild_id=? AND geofs_id=?",
            (interaction.guild_id,str(geofs_id).strip()),
        ).fetchone()
        if not row:
            return await interaction.response.send_message("No RAF roster entry for that GeoFS ID.", ephemeral=True)
        discord_id,callsign,status,registered_at,registered_by,notes = row
        label = "RAF ROSTER VERIFIED" if status == "ROSTER_VERIFIED" else "PENDING RAF APPROVAL"
        text = (
            f"**{label}**\nGeoFS ID: `{str(geofs_id).strip()}`\nDiscord: <@{discord_id}>\n"
            f"Callsign on file: {discord.utils.escape_markdown(callsign or 'none')}\nRegistered: {registered_at} UTC"
        )
        if notes and interaction.user.guild_permissions.manage_guild:
            text += f"\nStaff notes: {discord.utils.escape_markdown(notes)}\nRegistered by: <@{registered_by}>"
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="raf_roster", description="View the RAF GeoFS roster")
    async def roster(self, interaction: discord.Interaction):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        rows = self.store.db.execute(
            "SELECT geofs_id,discord_id,callsign FROM force_roster WHERE guild_id=? AND status='ROSTER_VERIFIED' ORDER BY registered_at DESC LIMIT 50",
            (interaction.guild_id,),
        ).fetchall()
        lines = [f"`{gid}` · <@{did}> · {discord.utils.escape_markdown(cs or 'no callsign')}" for gid,did,cs in rows]
        await interaction.response.send_message(
            f"**ROYAL AIR FORCE — VERIFIED GEOFS ROSTER** ({len(rows)} shown)\n" + ("\n".join(lines) if lines else "No verified RAF pilots yet."),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="raf_pending", description="RAF staff: view pending roster requests")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def pending(self, interaction: discord.Interaction):
        rows = self.store.db.execute(
            "SELECT geofs_id,discord_id,callsign,registered_at FROM force_roster WHERE guild_id=? AND status='PENDING' ORDER BY registered_at ASC LIMIT 50",
            (interaction.guild_id,),
        ).fetchall()
        lines=[f"`{gid}` · <@{did}> · {discord.utils.escape_markdown(cs or 'no callsign')} · {ts} UTC" for gid,did,cs,ts in rows]
        await interaction.response.send_message("**PENDING RAF ROSTER REQUESTS**\n"+("\n".join(lines) if lines else "None."),ephemeral=True,allowed_mentions=discord.AllowedMentions.none())


async def setup(bot):
    await bot.add_cog(ForceRegistry(bot))
