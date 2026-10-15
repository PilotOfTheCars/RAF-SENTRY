"""Live, observational RAF Discord briefings. No invented combat outcomes."""
import math
from collections import Counter
import discord
from discord import app_commands
from discord.ext import commands
from sentry.headless_probe import headless_probe
from sentry.registry import classify_callsign

def contacts():
    return list(headless_probe.contacts.values())

def category(c):
    d = classify_callsign(str(c.get("callsign") or ""))
    return str(d.get("name") or d.get("tag") or "Unclassified")[:50]

def coordinates(c):
    try:
        lat = float(c.get("lat"))
        lon = float(c.get("lon"))
        if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    except (TypeError, ValueError):
        pass
    return None

def distance_nm(a,b,c,d):
    p1,p2=math.radians(a),math.radians(c)
    dp=math.radians(c-a)
    dl=math.radians((d-b+180)%360-180)
    x=math.sin(dp/2)**2+math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 3440.065*2*math.asin(min(1,math.sqrt(x)))

def line(c):
    cs=discord.utils.escape_markdown(str(c.get("callsign") or "UNKNOWN")[:48])
    return f"{cs} · {category(c)} · AC {str(c.get('aircraft') or '?')[:12]}"

class Briefings(commands.Cog):
    def __init__(self, bot):
        self.bot=bot

    @app_commands.command(name="sentry_sitrep", description="Live worldwide GeoFS situation report")
    async def sitrep(self, interaction: discord.Interaction):
        cs=contacts()
        if not cs:
            return await interaction.response.send_message("No live GeoFS contacts available.",ephemeral=True)
        groups=Counter(category(c) for c in cs)
        e=discord.Embed(title="RAF SENTRY — GLOBAL SITREP",color=0x61c8ff,
            description=f"**{len(cs):,}** live contacts observed. Force classifications come from callsign tags, not verified membership.")
        e.add_field(name="Force distribution",value="\n".join(f"**{discord.utils.escape_markdown(k)}**: {v}" for k,v in groups.most_common(12))[:1024] or "None",inline=False)
        e.add_field(name="Radar status",value=str(headless_probe.status().get("map_state","unknown")),inline=True)
        e.set_footer(text="Live observational intelligence; not proof of hostile intent or combat results.")
        await interaction.response.send_message(embed=e)

    @app_commands.command(name="sentry_sector",description="List live traffic within a geographic sector")
    async def sector(self,interaction:discord.Interaction,latitude:app_commands.Range[float,-90,90],longitude:app_commands.Range[float,-180,180],radius_nm:app_commands.Range[float,1,500]=100):
        found=[]
        for c in contacts():
            p=coordinates(c)
            if p:
                d=distance_nm(latitude,longitude,*p)
                if d<=radius_nm:found.append((d,c))
        found.sort(key=lambda x:x[0])
        msg=f"**SENTRY SECTOR — {latitude:.3f}, {longitude:.3f} · {radius_nm:g} NM**\n{len(found)} observed contacts\n"
        msg+="\n".join(f"`{d:.1f} NM` {line(c)}" for d,c in found[:15]) or "No observed traffic."
        if len(found)>15:msg+=f"\n…and {len(found)-15} additional contacts."
        await interaction.response.send_message(msg[:1950],ephemeral=True)

    @app_commands.command(name="sentry_force_compare",description="Compare two force callsign tags in live GeoFS traffic")
    async def compare(self,interaction:discord.Interaction,first_tag:str,second_tag:str):
        tags=[first_tag.strip().upper().strip("[]"),second_tag.strip().upper().strip("[]")]
        if not all(1<=len(t)<=12 and t.isalnum() for t in tags):
            return await interaction.response.send_message("Use two alphanumeric callsign tags (for example UK and USA).",ephemeral=True)
        counts=[]
        for tag in tags:
            matches=[c for c in contacts() if f"[{tag}]" in str(c.get("callsign") or "").upper()]
            counts.append(matches)
        e=discord.Embed(title="SENTRY — FORCE TAG COMPARISON",color=0x61c8ff)
        for tag,match in zip(tags,counts):
            e.add_field(name=f"[{tag}] — {len(match)} observed",value="\n".join(line(c) for c in match[:5])[:1024] or "No live contacts",inline=True)
        e.set_footer(text="Tag counts are observational; tags are not proof of verified affiliation.")
        await interaction.response.send_message(embed=e)

    @app_commands.command(name="sentry_airspace_alert",description="Draft a staff-only live airspace traffic advisory")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def alert(self,interaction:discord.Interaction,latitude:app_commands.Range[float,-90,90],longitude:app_commands.Range[float,-180,180],radius_nm:app_commands.Range[float,1,500]=50):
        found=[]
        for c in contacts():
            p=coordinates(c)
            if p and distance_nm(latitude,longitude,*p)<=radius_nm:found.append(c)
        groups=Counter(category(c) for c in found)
        e=discord.Embed(title="RAF SENTRY — AIRSPACE ADVISORY",color=0xffc857,
            description=f"Observed **{len(found)}** contacts within **{radius_nm:g} NM** of {latitude:.3f}, {longitude:.3f}.")
        e.add_field(name="Observed classifications",value="\n".join(f"{k}: {v}" for k,v in groups.most_common(8))[:1024] or "No traffic",inline=False)
        e.set_footer(text="Staff-only draft. No automatic threat determination or announcement.")
        await interaction.response.send_message(embed=e,ephemeral=True)

async def setup(bot):
    await bot.add_cog(Briefings(bot))
