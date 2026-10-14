"""Advanced RAF SENTRY administration and intelligence utilities."""
import os

import discord
from discord import app_commands
from discord.ext import commands

from sentry.ops_store import OpsStore
from sentry.storage import Store
from sentry.territory import territory_engine

DB_PATH=os.getenv("SENTRY_DB_PATH","./sentry.sqlite3")
OPS=OpsStore(DB_PATH)
STATS=Store(DB_PATH)
OPS.db.execute("""CREATE TABLE IF NOT EXISTS territory_runtime_overrides(
    force TEXT NOT NULL,
    country TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(force,country)
)""")
OPS.db.commit()


def _apply_overrides():
    for force,country,enabled in OPS.db.execute("SELECT force,country,enabled FROM territory_runtime_overrides"):
        if enabled: territory_engine.add_country(country,force)
        else: territory_engine.remove_country(country,force)


class AdminOps(commands.Cog):
    def __init__(self,bot): self.bot=bot

    async def cog_load(self):
        if not territory_engine.ready:
            await territory_engine.load()
        _apply_overrides()

    @app_commands.command(name="sentry_territory_add",description="Staff: add a whole-country RAF monitoring sector")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def territory_add(self,interaction:discord.Interaction,country_name:str):
        resolved=territory_engine.add_country(country_name)
        if not resolved:
            return await interaction.response.send_message("Country name was not uniquely found in the boundary dataset.",ephemeral=True)
        OPS.db.execute("INSERT INTO territory_runtime_overrides(force,country,enabled) VALUES(?,?,1) ON CONFLICT(force,country) DO UPDATE SET enabled=1,updated_at=CURRENT_TIMESTAMP",(territory_engine.our_force,resolved));OPS.db.commit()
        await interaction.response.send_message(f"Added **{resolved}** to RAF monitoring. Existing split/custom polygons still come from the versioned territory file.",ephemeral=True)

    @app_commands.command(name="sentry_territory_remove",description="Staff: remove a whole-country RAF monitoring sector")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def territory_remove(self,interaction:discord.Interaction,country_name:str):
        resolved=territory_engine.resolve_country(country_name) or country_name.strip()
        territory_engine.remove_country(resolved)
        OPS.db.execute("INSERT INTO territory_runtime_overrides(force,country,enabled) VALUES(?,?,0) ON CONFLICT(force,country) DO UPDATE SET enabled=0,updated_at=CURRENT_TIMESTAMP",(territory_engine.our_force,resolved));OPS.db.commit()
        await interaction.response.send_message(f"Removed **{resolved}** from whole-country RAF monitoring.",ephemeral=True)

    @app_commands.command(name="sentry_territory_reload",description="Staff: reload territory boundaries and reapply runtime overrides")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def territory_reload(self,interaction:discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await territory_engine.load();_apply_overrides()
        await interaction.followup.send(f"Territory engine reloaded · map `{territory_engine.version}` · {'READY' if territory_engine.ready else territory_engine.last_error}",ephemeral=True)

    @app_commands.command(name="sentry_trainer_assignment",description="View the trainer assigned to a trainee")
    async def trainer_assignment(self,interaction:discord.Interaction,trainee:discord.Member):
        row=OPS.trainer_for(interaction.guild_id,trainee.id)
        if not row:return await interaction.response.send_message(f"{trainee.display_name} has no assigned trainer.",ephemeral=True)
        await interaction.response.send_message(f"**{trainee.display_name}** → trainer <@{row[0]}> · assigned {row[1]}",allowed_mentions=discord.AllowedMentions.none(),ephemeral=True)

    @app_commands.command(name="sentry_training_all",description="Staff: show recent training logs across the server")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def training_all(self,interaction:discord.Interaction):
        rows=OPS.db.execute("SELECT id,trainee_id,trainer_id,topic,score,created_at FROM training_logs WHERE guild_id=? ORDER BY id DESC LIMIT 20",(interaction.guild_id,)).fetchall()
        lines=[f"`#{i}` trainee <@{tr}> · trainer <@{inst}> · **{topic}** · {('%.0f/100'%score) if score is not None else 'no score'} · {created}" for i,tr,inst,topic,score,created in rows]
        await interaction.response.send_message("**RECENT RAF TRAINING LOGS**\n"+("\n".join(lines) if lines else "No logs."),allowed_mentions=discord.AllowedMentions.none(),ephemeral=True)

    @app_commands.command(name="sentry_training_delete",description="Staff: delete one training log")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def training_delete(self,interaction:discord.Interaction,log_id:int):
        cur=OPS.db.execute("DELETE FROM training_logs WHERE guild_id=? AND id=?",(interaction.guild_id,log_id));OPS.db.commit()
        await interaction.response.send_message("Training log deleted." if cur.rowcount else "Training log not found.",ephemeral=True)

    @app_commands.command(name="sentry_training_clear",description="Admin: delete all training logs for a trainee")
    @app_commands.checks.has_permissions(administrator=True)
    async def training_clear(self,interaction:discord.Interaction,trainee:discord.Member,confirm:bool=False):
        if not confirm:return await interaction.response.send_message("Run with `confirm: True` to delete every training log for that trainee.",ephemeral=True)
        cur=OPS.db.execute("DELETE FROM training_logs WHERE guild_id=? AND trainee_id=?",(interaction.guild_id,trainee.id));OPS.db.commit()
        await interaction.response.send_message(f"Deleted **{cur.rowcount}** training log(s) for {trainee.display_name}.",ephemeral=True)

    @app_commands.command(name="sentry_callsign_change",description="Staff: post a standard RAF callsign-change notice")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def callsign_change(self,interaction:discord.Interaction,old_callsign:str,new_callsign:str,member:discord.Member|None=None):
        who=f" for {member.mention}" if member else ""
        await interaction.response.send_message(f"**RAF CALLSIGN CHANGE{who}**\n`{old_callsign[:64]}` → **`{new_callsign[:64]}`**\nSENTRY will treat the new callsign separately until the GeoFS account ID/verified link associates the aliases.",allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sentry_intruder_leaderboard",description="Rank learned GeoFS profiles by RAF-territory incursions")
    async def intruder_leaderboard(self,interaction:discord.Interaction):
        rows=STATS.db.execute("SELECT acid,last_callsign,intrusions,max_penetration_nm FROM geofs_pilot_stats WHERE intrusions>0 ORDER BY intrusions DESC,max_penetration_nm DESC LIMIT 15").fetchall()
        lines=[f"**{i}. {discord.utils.escape_markdown(cs or acid or 'unknown')}** · {n} incursions · max {depth:.1f} NM · `{acid or 'no acid'}`" for i,(acid,cs,n,depth) in enumerate(rows,1)]
        await interaction.response.send_message("**SENTRY INTRUSION LEADERBOARD**\n"+("\n".join(lines) if lines else "No learned incursions yet.") + "\n\n*Operational GeoFS statistics only; not a disciplinary finding.*")

    @app_commands.command(name="sentry_risk",description="Show a simple operational risk heuristic for a learned GeoFS pilot")
    async def risk(self,interaction:discord.Interaction,query:str):
        row=STATS.geofs_pilot(query)
        if not row:return await interaction.response.send_message("No learned profile.",ephemeral=True)
        key,acid,first,last,sightings,aliases,cs,force,aircraft,max_alt,max_speed,distance,intrusions,max_pen=row
        score=min(100,round(intrusions*12+min(max_pen,200)/4+min(sightings,500)/50))
        if force in {"U","UTP"}:score=min(100,score+20)
        band="LOW" if score<25 else "ELEVATED" if score<50 else "HIGH" if score<75 else "SEVERE"
        e=discord.Embed(title=f"SENTRY RISK HEURISTIC — {cs or acid or key}",colour=0xFF5757 if score>=75 else 0xFFD76A)
        e.add_field(name="Score",value=f"**{score}/100 · {band}**",inline=True)
        e.add_field(name="Incursions",value=str(intrusions),inline=True)
        e.add_field(name="Max penetration",value=f"{max_pen:.1f} NM",inline=True)
        e.add_field(name="Observed samples",value=f"{sightings:,}",inline=True)
        e.add_field(name="Force tag",value=force or "unknown",inline=True)
        e.set_footer(text="Heuristic for roleplay prioritisation only; not identity verification, guilt or engagement authority.")
        await interaction.response.send_message(embed=e)


async def setup(bot):
    await bot.add_cog(AdminOps(bot))
