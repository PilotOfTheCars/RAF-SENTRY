"""RAF SENTRY operational command suite.

Adds the administration/operations features normally spread across several RAF
bots while keeping live GeoFS telemetry separate from manually validated GMRP
records.  Nothing here automatically validates combat outcomes.
"""
import asyncio
import math
import os
import time

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from sentry.headless_probe import headless_probe
from sentry.ops_store import OpsStore
from sentry.registry import classify_callsign
from sentry.storage import Store

DB_PATH = os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3")
OPS = OpsStore(DB_PATH)
RADAR_STORE = Store(DB_PATH)
ALERT_CHANNEL_ID = int(os.getenv("SENTRY_ALERT_CHANNEL_ID", "0") or 0)
PUBLIC_URL = os.getenv("SENTRY_PUBLIC_URL", "https://raf-sentry.onrender.com").rstrip("/")
AWC = "https://aviationweather.gov/api/data"
UA = {"User-Agent": "RAF-SENTRY-GeoFS/1.0"}
VALID_STATES = ("OBSERVED", "ASSESSED", "OFFICIALLY_VALIDATED")


def _contacts():
    return list(headless_probe.contacts.values())


def _pilot_key(c):
    acid = c.get("account_id")
    return str(acid) if acid not in (None, "") else str(c.get("id") or "")


def _callsign(c):
    return str(c.get("callsign") or "UNKNOWN")[:64]


def _co(c):
    return c.get("co") or []


def _ft(c):
    try:
        return round(float(_co(c)[2]) * 3.28084)
    except (TypeError, ValueError, IndexError):
        return 0


def _distance_nm(lat1, lon1, lat2, lon2):
    r = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2-lat1); dl = math.radians(lon2-lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*r*math.atan2(math.sqrt(a), math.sqrt(max(0.0,1-a)))


def _find_live(query):
    q = str(query or "").strip().upper()
    rows = []
    for c in _contacts():
        acid = str(c.get("account_id") or "").upper()
        cs = _callsign(c).upper()
        if q and (q == acid or q in cs):
            rows.append(c)
    return rows


def _linked_stats(guild_id, user_id):
    link = OPS.link(guild_id, user_id)
    if not link:
        return None, None
    acid, callsign, verified, updated = link
    return link, RADAR_STORE.geofs_pilot(acid or callsign)


def _stats_distance(row):
    try:
        return float(row[11]) if row else None
    except (TypeError, ValueError, IndexError):
        return None


def _live_line(c):
    cls = classify_callsign(_callsign(c))
    co = _co(c)
    try: pos = f"{float(co[0]):.3f},{float(co[1]):.3f}"
    except Exception: pos = "?"
    return f"**{discord.utils.escape_markdown(_callsign(c))}** · `{c.get('account_id') or 'no acid'}` · {cls.get('tag') or 'no tag'} · AC {c.get('aircraft','?')} · {_ft(c):,} ft · `{pos}`"


class Links(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)
        self.add_item(discord.ui.Button(label="Global Radar", url=f"{PUBLIC_URL}/radar"))


class Operations(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.watch_present = set()
        self.reminder_loop.start()
        self.watch_loop.start()

    def cog_unload(self):
        self.reminder_loop.cancel(); self.watch_loop.cancel()

    async def _alert_channel(self):
        if not ALERT_CHANNEL_ID:
            return None
        c = self.bot.get_channel(ALERT_CHANNEL_ID)
        if c is None:
            try: c = await self.bot.fetch_channel(ALERT_CHANNEL_ID)
            except Exception: return None
        return c

    @tasks.loop(seconds=20)
    async def reminder_loop(self):
        for rid, user_id, channel_id, message in OPS.due_reminders():
            try:
                channel = self.bot.get_channel(channel_id) or await self.bot.fetch_channel(channel_id)
                await channel.send(f"<@{user_id}> **SENTRY REMINDER** — {discord.utils.escape_mentions(message)}", allowed_mentions=discord.AllowedMentions(users=True,roles=False,everyone=False))
                OPS.mark_reminder_sent(rid)
            except Exception:
                # Leave unsent for a later retry.
                pass

    @reminder_loop.before_loop
    async def before_reminders(self): await self.bot.wait_until_ready()

    @tasks.loop(seconds=10)
    async def watch_loop(self):
        watches = OPS.watches()
        current = set()
        channel = await self._alert_channel() if watches else None
        for wid, guild_id, query, reason, created_by in watches:
            for c in _find_live(query):
                key = _pilot_key(c)
                marker = (wid, key)
                current.add(marker)
                if marker in self.watch_present or channel is None:
                    continue
                embed = discord.Embed(title="SENTRY WATCHLIST HIT", colour=0xFFB347, description=_live_line(c))
                embed.add_field(name="Watch", value=f"#{wid} `{query}`", inline=True)
                embed.add_field(name="Reason", value=reason or "No reason supplied", inline=False)
                embed.set_footer(text="Automated live sighting; not identity verification")
                await channel.send(embed=embed, view=Links(), allowed_mentions=discord.AllowedMentions.none())
        self.watch_present = current

    @watch_loop.before_loop
    async def before_watch(self): await self.bot.wait_until_ready()

    # ---- Basic / user / search -------------------------------------------------
    @app_commands.command(name="sentry_ping", description="Check SENTRY Discord and radar health")
    async def ping(self, interaction: discord.Interaction):
        s=headless_probe.status(); await interaction.response.send_message(f"**SENTRY PING** · Discord `{self.bot.latency*1000:.0f} ms` · radar `{s.get('map_state',s.get('state','?'))}` · `{s.get('contacts',0)}` tracks",ephemeral=True)

    @app_commands.command(name="sentry_link_geofs", description="Link your Discord account to a GeoFS account ID (self-claimed)")
    async def link_geofs(self, interaction: discord.Interaction, account_id: str, callsign: str):
        if not interaction.guild_id: return await interaction.response.send_message("Server only.",ephemeral=True)
        OPS.set_link(interaction.guild_id,interaction.user.id,account_id,callsign,False)
        await interaction.response.send_message("GeoFS link saved as **SELF-CLAIMED / UNVERIFIED**. Staff can verify it with `/sentry_verify_link`.",ephemeral=True)

    @app_commands.command(name="sentry_verify_link", description="Staff-verify a Discord to GeoFS account link")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def verify_link(self, interaction: discord.Interaction, member: discord.Member):
        row=OPS.link(interaction.guild_id,member.id)
        if not row:return await interaction.response.send_message("That member has no GeoFS link.",ephemeral=True)
        OPS.set_link(interaction.guild_id,member.id,row[0],row[1],True)
        await interaction.response.send_message(f"Verified GeoFS link for {member.mention}.",ephemeral=True)

    @app_commands.command(name="sentry_unlink_geofs", description="Remove your Discord to GeoFS link")
    async def unlink_geofs(self, interaction: discord.Interaction):
        if interaction.guild_id: OPS.unlink(interaction.guild_id,interaction.user.id)
        await interaction.response.send_message("GeoFS link removed.",ephemeral=True)

    @app_commands.command(name="sentry_user_info", description="Show RAF/GeoFS information about a Discord member")
    async def user_info(self, interaction: discord.Interaction, member: discord.Member | None = None):
        if not interaction.guild_id:return await interaction.response.send_message("Server only.",ephemeral=True)
        member=member or interaction.user; link,stats=_linked_stats(interaction.guild_id,member.id)
        e=discord.Embed(title=f"SENTRY USER — {member.display_name}",colour=0x61C8FF)
        e.add_field(name="Discord",value=f"{member.mention}\n`{member.id}`",inline=True)
        e.add_field(name="Roles",value=str(max(0,len(member.roles)-1)),inline=True)
        if link:
            acid,cs,verified,updated=link;e.add_field(name="GeoFS link",value=f"`{acid}` · **{cs}**\n{'VERIFIED' if verified else 'SELF-CLAIMED'}",inline=False)
            live=_find_live(acid) or _find_live(cs)
            e.add_field(name="Live",value="YES" if live else "not currently observed",inline=True)
            if stats:e.add_field(name="Learned samples",value=f"{stats[4]:,}",inline=True)
        else:e.add_field(name="GeoFS link",value="None",inline=False)
        await interaction.response.send_message(embed=e,view=Links(),ephemeral=True)

    @app_commands.command(name="sentry_search", description="Search live radar and learned GeoFS profiles by ID/callsign")
    async def search(self, interaction: discord.Interaction, query: str):
        live=_find_live(query); learned=RADAR_STORE.geofs_pilot(query)
        lines=[_live_line(c) for c in live[:10]]
        if learned: lines.append(f"\n**Learned profile:** `{learned[1] or learned[0]}` · {learned[6]} · {learned[4]:,} samples · {learned[12]} incursions")
        await interaction.response.send_message("**SENTRY SEARCH**\n"+("\n".join(lines) if lines else "No match."),view=Links(),ephemeral=True)

    @app_commands.command(name="sentry_search_keyword", description="Search current pilot callsigns for a keyword")
    async def search_keyword(self, interaction: discord.Interaction, keyword: str):
        rows=_find_live(keyword)[:20]
        await interaction.response.send_message("**LIVE CALLSIGN SEARCH**\n"+("\n".join(_live_line(c) for c in rows) if rows else "No live match."),ephemeral=True)

    # ---- Proximity / formations ------------------------------------------------
    @app_commands.command(name="sentry_pilot_near_pilot", description="Find aircraft near a live pilot")
    async def pilot_near_pilot(self, interaction: discord.Interaction, pilot: str, radius_nm: app_commands.Range[float,1,500]=50.0, mrp_only: bool=False):
        target=_find_live(pilot)
        if not target:return await interaction.response.send_message("Target pilot is not live.",ephemeral=True)
        t=target[0];co=_co(t)
        try:lat,lon=float(co[0]),float(co[1])
        except Exception:return await interaction.response.send_message("Target has no valid position.",ephemeral=True)
        found=[]
        for c in _contacts():
            if c is t:continue
            if mrp_only and not classify_callsign(_callsign(c)).get("tag"):continue
            cc=_co(c)
            try:d=_distance_nm(lat,lon,float(cc[0]),float(cc[1]))
            except Exception:continue
            if d<=radius_nm:found.append((d,c))
        found.sort(key=lambda x:x[0])
        await interaction.response.send_message(f"**SENTRY PROXIMITY — {_callsign(t)}**\n"+("\n".join(f"`{d:6.1f} NM` {_live_line(c)}" for d,c in found[:15]) if found else "No matching aircraft nearby."),view=Links())

    @app_commands.command(name="sentry_formation", description="Detect a local cluster/formation around a live pilot")
    async def formation(self, interaction: discord.Interaction, pilot: str, radius_nm: app_commands.Range[float,1,100]=10.0):
        target=_find_live(pilot)
        if not target:return await interaction.response.send_message("Target pilot is not live.",ephemeral=True)
        t=target[0];co=_co(t)
        try:lat,lon=float(co[0]),float(co[1])
        except Exception:return await interaction.response.send_message("No valid target position.",ephemeral=True)
        members=[]
        for c in _contacts():
            cc=_co(c)
            try:d=_distance_nm(lat,lon,float(cc[0]),float(cc[1]))
            except Exception:continue
            if d<=radius_nm:members.append((d,c))
        members.sort(key=lambda x:x[0])
        await interaction.response.send_message(f"**SENTRY FORMATION/CLUSTER — {len(members)} TRACKS WITHIN {radius_nm:g} NM**\n"+"\n".join(f"`{d:5.1f}` {_live_line(c)}" for d,c in members[:20]),view=Links())

    # ---- Patrols ---------------------------------------------------------------
    @app_commands.command(name="sentry_patrol_start", description="Start a RAF patrol session")
    async def patrol_start(self, interaction: discord.Interaction, notes: str=""):
        if not interaction.guild_id:return await interaction.response.send_message("Server only.",ephemeral=True)
        link,stats=_linked_stats(interaction.guild_id,interaction.user.id);acid=link[0] if link else "";cs=link[1] if link else interaction.user.display_name
        pid=OPS.start_patrol(interaction.guild_id,interaction.user.id,cs,acid,_stats_distance(stats),notes)
        if not pid:return await interaction.response.send_message("You already have an active patrol.",ephemeral=True)
        await interaction.response.send_message(f"**PATROL #{pid} STARTED** · {cs}\nUse `/sentry_patrol_end` when finished.")

    @app_commands.command(name="sentry_patrol_end", description="End your active RAF patrol")
    async def patrol_end(self, interaction: discord.Interaction):
        if not interaction.guild_id:return await interaction.response.send_message("Server only.",ephemeral=True)
        _,stats=_linked_stats(interaction.guild_id,interaction.user.id);row=OPS.end_patrol(interaction.guild_id,interaction.user.id,_stats_distance(stats))
        if not row:return await interaction.response.send_message("No active patrol.",ephemeral=True)
        pid,cs,start,end,sd,ed=row;mins=(end-start)/60;dist=max(0,(ed or 0)-(sd or 0)) if sd is not None and ed is not None else None
        await interaction.response.send_message(f"**PATROL #{pid} COMPLETE** · {mins:.0f} min"+(f" · ~{dist:.0f} NM observed" if dist is not None else ""))

    @app_commands.command(name="sentry_patrol_stats", description="View patrol statistics")
    async def patrol_stats(self, interaction: discord.Interaction, member: discord.Member | None=None):
        if not interaction.guild_id:return await interaction.response.send_message("Server only.",ephemeral=True)
        m=member or interaction.user;n,seconds,distance=OPS.patrol_stats(interaction.guild_id,m.id)
        await interaction.response.send_message(f"**PATROL STATS — {m.display_name}**\nPatrols: **{n}**\nLogged time: **{seconds/3600:.1f} h**\nObserved GeoFS distance: **{distance:.0f} NM**")

    @app_commands.command(name="sentry_patrol_leaderboard", description="View RAF patrol leaderboard")
    async def patrol_leaderboard(self, interaction: discord.Interaction):
        rows=OPS.patrol_leaderboard(interaction.guild_id,15);lines=[f"**{i}.** <@{uid}> · {sec/3600:.1f} h · {n} patrols · {dist:.0f} NM" for i,(uid,n,sec,dist) in enumerate(rows,1)]
        await interaction.response.send_message("**SENTRY PATROL LEADERBOARD**\n"+("\n".join(lines) if lines else "No patrol data."),allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sentry_patrollers", description="View active RAF patrols")
    async def patrollers(self, interaction: discord.Interaction):
        now=int(time.time());rows=OPS.active_patrols(interaction.guild_id);lines=[f"<@{uid}> · **{cs}** · {(now-start)/60:.0f} min" for _,uid,cs,start in rows]
        await interaction.response.send_message("**ACTIVE RAF PATROLS**\n"+("\n".join(lines) if lines else "No active patrols."),allowed_mentions=discord.AllowedMentions.none())

    # ---- Training --------------------------------------------------------------
    @app_commands.command(name="sentry_training_log", description="Staff: log a training session")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def training_log(self, interaction: discord.Interaction, trainee: discord.Member, topic: str, score: float|None=None, notes: str=""):
        if score is not None and not 0<=score<=100:return await interaction.response.send_message("Score must be 0–100.",ephemeral=True)
        lid=OPS.add_training(interaction.guild_id,trainee.id,interaction.user.id,topic,score,notes)
        await interaction.response.send_message(f"Training log **#{lid}** saved for {trainee.mention}.",ephemeral=True)

    @app_commands.command(name="sentry_training_logs", description="View recent training logs for a member")
    async def training_logs(self, interaction: discord.Interaction, trainee: discord.Member|None=None):
        trainee=trainee or interaction.user;rows=OPS.training_logs(interaction.guild_id,trainee.id,12)
        lines=[f"`#{i}` {topic} · {('%.0f/100'%score) if score is not None else 'no score'} · trainer <@{trainer}> · {created}" for i,trainer,topic,score,notes,created in rows]
        await interaction.response.send_message(f"**TRAINING — {trainee.display_name}**\n"+("\n".join(lines) if lines else "No logs."),allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sentry_trainer_assign", description="Staff: assign a trainer to a trainee")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def trainer_assign(self, interaction: discord.Interaction, trainee: discord.Member, trainer: discord.Member):
        OPS.set_trainer(interaction.guild_id,trainee.id,trainer.id);await interaction.response.send_message(f"Assigned {trainer.mention} to {trainee.mention}.",ephemeral=True)

    @app_commands.command(name="sentry_trainer_remove", description="Staff: remove a trainee's trainer")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def trainer_remove(self, interaction: discord.Interaction, trainee: discord.Member):
        OPS.remove_trainer(interaction.guild_id,trainee.id);await interaction.response.send_message("Trainer assignment removed.",ephemeral=True)

    @app_commands.command(name="sentry_trainer_stats", description="View instructor training statistics")
    async def trainer_stats(self, interaction: discord.Interaction, trainer: discord.Member|None=None):
        trainer=trainer or interaction.user;n,avg,hi,lo=OPS.training_stats(interaction.guild_id,trainer.id,True)
        await interaction.response.send_message(f"**TRAINER STATS — {trainer.display_name}**\nSessions: **{n}**\nAverage trainee score: **{avg:.1f}**" if avg is not None else f"**TRAINER STATS — {trainer.display_name}**\nNo sessions logged.")

    # ---- GMRP outcome logs -----------------------------------------------------
    @app_commands.command(name="sentry_log_kill", description="Staff: record a GMRP kill/disable with provenance")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(outcome=[app_commands.Choice(name="Kill",value="KILL"),app_commands.Choice(name="Disable",value="DISABLE")],state=[app_commands.Choice(name=s,value=s) for s in VALID_STATES])
    async def log_kill(self, interaction: discord.Interaction, killer_callsign: str, target_callsign: str, outcome: app_commands.Choice[str], state: app_commands.Choice[str], evidence: str=""):
        eid=OPS.add_engagement(interaction.guild_id,interaction.user.id,killer_callsign,target_callsign,outcome.value,state.value,evidence)
        await interaction.response.send_message(f"GMRP outcome **#{eid}** recorded as **{outcome.value} / {state.value}**. Radar does not automatically validate combat.",ephemeral=True)

    @app_commands.command(name="sentry_kill_logs", description="View manually recorded GMRP outcomes for a callsign")
    async def kill_logs(self, interaction: discord.Interaction, callsign: str):
        rows=OPS.engagements(interaction.guild_id,callsign,12);lines=[f"`#{i}` **{killer} → {target}** · {outcome} · {state} · {created}" for i,killer,target,outcome,state,evidence,created in rows]
        await interaction.response.send_message("**SENTRY GMRP OUTCOME LOGS**\n"+("\n".join(lines) if lines else "No logs."))

    @app_commands.command(name="sentry_kill_leaderboard", description="Leaderboard of officially validated recorded kills")
    async def kill_leaderboard(self, interaction: discord.Interaction):
        rows=OPS.kill_leaderboard(interaction.guild_id,15,True);await interaction.response.send_message("**VALIDATED KILL LEADERBOARD**\n"+("\n".join(f"**{i}. {cs}** — {n}" for i,(cs,n) in enumerate(rows,1)) if rows else "No officially validated kills recorded."))

    @app_commands.command(name="sentry_reset_kills", description="Admin: clear this server's SENTRY GMRP outcome logs")
    @app_commands.checks.has_permissions(administrator=True)
    async def reset_kills(self, interaction: discord.Interaction, confirm: bool=False):
        if not confirm:return await interaction.response.send_message("Run again with `confirm: True` to clear all outcome logs.",ephemeral=True)
        OPS.reset_engagements(interaction.guild_id);await interaction.response.send_message("Outcome logs cleared.",ephemeral=True)

    # ---- LOA / reminders -------------------------------------------------------
    @app_commands.command(name="sentry_loa", description="Start a leave-of-absence record")
    async def loa(self, interaction: discord.Interaction, reason: str, days: app_commands.Range[int,1,365]|None=None):
        lid=OPS.start_loa(interaction.guild_id,interaction.user.id,reason,days);await interaction.response.send_message(f"LOA **#{lid}** started"+(f" for {days} day(s)." if days else "."),ephemeral=True)

    @app_commands.command(name="sentry_unloa", description="End your active leave of absence")
    async def unloa(self, interaction: discord.Interaction):
        OPS.end_loa(interaction.guild_id,interaction.user.id);await interaction.response.send_message("Active LOA ended.",ephemeral=True)

    @app_commands.command(name="sentry_loa_list", description="View current RAF leave-of-absence records")
    async def loa_list(self, interaction: discord.Interaction):
        now=int(time.time());rows=OPS.active_loa(interaction.guild_id);lines=[]
        for _,uid,reason,start,ends in rows:
            end=f" · ends <t:{ends}:R>" if ends else "";lines.append(f"<@{uid}> · {discord.utils.escape_mentions(reason)}{end}")
        await interaction.response.send_message("**ACTIVE LOA**\n"+("\n".join(lines) if lines else "None."),allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sentry_reminder", description="Set a persistent SENTRY reminder")
    async def reminder(self, interaction: discord.Interaction, minutes: app_commands.Range[int,1,43200], message: str):
        rid=OPS.add_reminder(interaction.guild_id,interaction.user.id,interaction.channel_id,int(time.time())+minutes*60,message);await interaction.response.send_message(f"Reminder **#{rid}** set for <t:{int(time.time())+minutes*60}:R>.",ephemeral=True)

    # ---- Watchlists ------------------------------------------------------------
    @app_commands.command(name="sentry_watch_add", description="Staff: alert when a GeoFS ID/callsign appears")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def watch_add(self, interaction: discord.Interaction, query: str, reason: str=""):
        wid=OPS.add_watch(interaction.guild_id,query,reason,interaction.user.id);await interaction.response.send_message(f"Watch **#{wid}** armed for `{query}`.",ephemeral=True)

    @app_commands.command(name="sentry_watch_remove", description="Staff: remove a SENTRY watch")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def watch_remove(self, interaction: discord.Interaction, watch_id: int):
        OPS.remove_watch(interaction.guild_id,watch_id);await interaction.response.send_message("Watch removed.",ephemeral=True)

    @app_commands.command(name="sentry_watchlist", description="View active SENTRY pilot/ID watches")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def watchlist(self, interaction: discord.Interaction):
        rows=OPS.watches(interaction.guild_id);await interaction.response.send_message("**SENTRY WATCHLIST**\n"+("\n".join(f"`#{i}` **{q}** — {r or 'no reason'}" for i,_,q,r,_ in rows) if rows else "Empty."),ephemeral=True)

    # ---- Aviation utility data -------------------------------------------------
    async def _awc_text(self, product, icao):
        params={"ids":icao.strip().upper(),"format":"raw"}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12),headers=UA) as session:
            async with session.get(f"{AWC}/{product}",params=params) as r:
                if r.status==204:return None
                if r.status!=200:raise RuntimeError(f"AWC HTTP {r.status}")
                return (await r.text()).strip()

    async def _airport(self, icao):
        params={"ids":icao.strip().upper(),"format":"json"}
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12),headers=UA) as session:
            async with session.get(f"{AWC}/airport",params=params) as r:
                if r.status==204:return None
                if r.status!=200:raise RuntimeError(f"AWC HTTP {r.status}")
                data=await r.json(content_type=None)
        if isinstance(data,list) and data:data=data[0]
        if not isinstance(data,dict):return None
        def first(*keys):
            for k in keys:
                if data.get(k) not in (None,""):return data[k]
        lat=first("lat","latitude","latitude_deg");lon=first("lon","longitude","longitude_deg")
        return {"raw":data,"icao":first("icaoId","icao","id") or icao.upper(),"name":first("name","facilityName","site") or "Unknown airport","lat":lat,"lon":lon,"elev":first("elev","elevation","elevFt")}

    @app_commands.command(name="sentry_metar", description="Get current METAR from AviationWeather.gov")
    async def metar(self, interaction: discord.Interaction, icao: str):
        try:text=await self._awc_text("metar",icao)
        except Exception as e:return await interaction.response.send_message(f"METAR lookup failed: `{e}`",ephemeral=True)
        await interaction.response.send_message(f"**METAR {icao.upper()}**\n```{text or 'No current report.'}```")

    @app_commands.command(name="sentry_taf", description="Get current TAF from AviationWeather.gov")
    async def taf(self, interaction: discord.Interaction, icao: str):
        try:text=await self._awc_text("taf",icao)
        except Exception as e:return await interaction.response.send_message(f"TAF lookup failed: `{e}`",ephemeral=True)
        await interaction.response.send_message(f"**TAF {icao.upper()}**\n```{(text or 'No current forecast.')[:1800]}```")

    @app_commands.command(name="sentry_spawn_airport", description="Look up an airport/spawn point by ICAO")
    async def spawn_airport(self, interaction: discord.Interaction, icao: str):
        try:a=await self._airport(icao)
        except Exception as e:return await interaction.response.send_message(f"Airport lookup failed: `{e}`",ephemeral=True)
        if not a:return await interaction.response.send_message("Airport not found.",ephemeral=True)
        await interaction.response.send_message(f"**{a['icao']} — {a['name']}**\nPosition: `{a['lat']}, {a['lon']}`\nElevation: `{a['elev'] if a['elev'] is not None else '?'} ft`",ephemeral=True)

    @app_commands.command(name="sentry_pilot_near_airport", description="Find live GeoFS pilots near an airport")
    async def pilot_near_airport(self, interaction: discord.Interaction, icao: str, radius_nm: app_commands.Range[float,1,500]=50.0, mrp_only: bool=False):
        try:a=await self._airport(icao);lat=float(a['lat']);lon=float(a['lon'])
        except Exception:return await interaction.response.send_message("Could not resolve that airport's coordinates.",ephemeral=True)
        found=[]
        for c in _contacts():
            if mrp_only and not classify_callsign(_callsign(c)).get("tag"):continue
            cc=_co(c)
            try:d=_distance_nm(lat,lon,float(cc[0]),float(cc[1]))
            except Exception:continue
            if d<=radius_nm:found.append((d,c))
        found.sort(key=lambda x:x[0])
        await interaction.response.send_message(f"**SENTRY — TRAFFIC WITHIN {radius_nm:g} NM OF {a['icao']}**\n"+("\n".join(f"`{d:6.1f} NM` {_live_line(c)}" for d,c in found[:15]) if found else "No matching live traffic."),view=Links())


async def setup(bot):
    await bot.add_cog(Operations(bot))
