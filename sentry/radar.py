"""Discord-facing global GeoFS radar command centre."""
import math
import os
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from sentry.headless_probe import headless_probe
from sentry.registry import classify_callsign

PUBLIC_URL = os.getenv("SENTRY_PUBLIC_URL", "https://raf-sentry.onrender.com").rstrip("/")


def _ft(value):
    try:
        return round(float(value) * 3.28084)
    except (TypeError, ValueError):
        return 0


def _heading(contact):
    co = contact.get("co") or []
    try:
        return float(co[3]) % 360 if len(co) > 3 else 0.0
    except (TypeError, ValueError):
        return 0.0


def _age(contact):
    try:
        return max(0.0, time.monotonic() - float(contact.get("seen", time.monotonic())))
    except (TypeError, ValueError):
        return 0.0


def _classification(contact):
    return classify_callsign(str(contact.get("callsign") or ""))


def _is_mrp(contact):
    return bool(_classification(contact).get("tag"))


def _category(contact):
    c = _classification(contact)
    tag = str(c.get("tag") or "").upper()
    status = c.get("status")
    if tag == "UK":
        return "RAF"
    if status == "HOSTILE_BY_RAF_POLICY":
        return "HOSTILE"
    if status == "DIPLOMACY_UNDETERMINED":
        return "FORCE"
    if status == "AMBIGUOUS":
        return "AMBIGUOUS"
    return "UNKNOWN"


def _colour(category):
    return {
        "RAF": 0x61C8FF,
        "HOSTILE": 0xFF5757,
        "FORCE": 0xFFD76A,
        "AMBIGUOUS": 0xD982FF,
        "UNKNOWN": 0x9FB9A5,
    }.get(category, 0x65FF88)


def _line(contact):
    co = contact.get("co") or [0, 0, 0, 0, 0, 0]
    callsign = discord.utils.escape_markdown(str(contact.get("callsign") or "UNKNOWN")[:40])
    cls = _classification(contact)
    category = _category(contact)
    force = cls.get("name") or "Unknown"
    return (
        f"`{category:<9}` **{callsign}** | {discord.utils.escape_markdown(force[:24])} | "
        f"AC {contact.get('aircraft', '?')} | {_ft(co[2]):,} ft | HDG {_heading(contact):03.0f} | {_age(contact):.0f}s"
    )


def _contacts():
    return list(headless_probe.contacts.values())


def _feed_live(status):
    return status.get("map_state") == "connected" or status.get("state") in {"connected", "global_map_connected"}


def _haversine_nm(lat1, lon1, lat2, lon2):
    r_nm = 3440.065
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * r_nm * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _embed_for_contact(contact):
    co = contact.get("co") or [0, 0, 0, 0, 0, 0]
    callsign = str(contact.get("callsign") or "UNKNOWN")[:64]
    cls = _classification(contact)
    category = _category(contact)
    embed = discord.Embed(
        title=f"SENTRY TRACK — {callsign}",
        colour=_colour(category),
        description=f"**{category}** · {cls.get('name') or 'Unknown'}\nClaimed callsign classification only; not verified identity.",
    )
    embed.add_field(name="Aircraft", value=f"ID `{contact.get('aircraft', '?')}`", inline=True)
    embed.add_field(name="Altitude", value=f"{_ft(co[2]):,} ft", inline=True)
    embed.add_field(name="Heading", value=f"{_heading(contact):03.0f}°", inline=True)
    if len(co) >= 2:
        try:
            embed.add_field(name="Position", value=f"`{float(co[0]):.5f}, {float(co[1]):.5f}`", inline=False)
        except (TypeError, ValueError):
            pass
    embed.add_field(name="Track age", value=f"{_age(contact):.0f} s", inline=True)
    embed.add_field(name="Source", value=str(contact.get("source") or "map"), inline=True)
    embed.set_footer(text="RAF SENTRY global GeoFS /map feed")
    return embed


class RadarLinks(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=120)
        self.add_item(discord.ui.Button(label="Open Global Radar", url=f"{PUBLIC_URL}/radar"))
        self.add_item(discord.ui.Button(label="Health", url=f"{PUBLIC_URL}/health"))


class Radar(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.presence_loop.start()

    def cog_unload(self):
        self.presence_loop.cancel()

    @tasks.loop(seconds=60)
    async def presence_loop(self):
        s = headless_probe.status()
        tracks = s.get("contacts", 0)
        if _feed_live(s):
            mrp = sum(1 for c in _contacts() if _is_mrp(c))
            activity = discord.Activity(type=discord.ActivityType.watching, name=f"{tracks} GeoFS tracks · {mrp} MRP")
            await self.bot.change_presence(status=discord.Status.online, activity=activity)
        else:
            await self.bot.change_presence(status=discord.Status.idle, activity=discord.Game(name="SENTRY feed reconnecting"))

    @presence_loop.before_loop
    async def before_presence_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="sentry_satellite", description="Show global GeoFS collection health")
    async def satellite(self, interaction: discord.Interaction):
        s = headless_probe.status()
        live = _feed_live(s)
        embed = discord.Embed(
            title="SENTRY SATELLITE — GLOBAL FEED STATUS",
            colour=0x65FF88 if live else 0xFF5757,
            description="Worldwide GeoFS traffic is sourced from the broad `/map` snapshot; `/update` is only a local-session diagnostic.",
        )
        embed.add_field(name="Global feed", value=f"**{s.get('map_state', s.get('state', '?'))}**", inline=True)
        embed.add_field(name="Stored tracks", value=str(s.get("contacts", 0)), inline=True)
        embed.add_field(name="Snapshot users", value=str(s.get("map_user_count", s.get("server_user_count", "?"))), inline=True)
        embed.add_field(name="Map HTTP", value=str(s.get("map_last_http_status", "?")), inline=True)
        embed.add_field(name="Snapshots", value=str(s.get("map_poll_successes", 0)), inline=True)
        embed.add_field(name="Users in last map", value=str(s.get("map_last_users_in_response", 0)), inline=True)
        if s.get("map_last_error"):
            embed.add_field(name="Last map error", value=f"`{discord.utils.escape_markdown(str(s['map_last_error'])[:180])}`", inline=False)
        await interaction.response.send_message(embed=embed, view=RadarLinks(), ephemeral=True)

    @app_commands.command(name="sentry_radar", description="Show the current global GeoFS radar picture")
    @app_commands.choices(scope=[
        app_commands.Choice(name="All GeoFS traffic", value="all"),
        app_commands.Choice(name="MRP traffic only", value="mrp"),
        app_commands.Choice(name="RAF only", value="raf"),
        app_commands.Choice(name="Hostile-policy tags", value="hostile"),
        app_commands.Choice(name="Registered forces", value="forces"),
    ])
    async def radar(self, interaction: discord.Interaction, scope: app_commands.Choice[str] | None = None):
        s = headless_probe.status()
        if not _feed_live(s):
            return await interaction.response.send_message(
                f"Global radar feed is not live (`{s.get('map_state', s.get('state', '?'))}`). Use `/sentry_satellite` for diagnostics.",
                ephemeral=True,
            )
        mode = scope.value if scope else "all"
        rows = _contacts()
        if mode == "mrp":
            rows = [c for c in rows if _is_mrp(c)]
        elif mode == "raf":
            rows = [c for c in rows if _category(c) == "RAF"]
        elif mode == "hostile":
            rows = [c for c in rows if _category(c) == "HOSTILE"]
        elif mode == "forces":
            rows = [c for c in rows if _category(c) in {"RAF", "FORCE", "HOSTILE", "AMBIGUOUS"}]
        rows = sorted(rows, key=lambda c: (_age(c), str(c.get("callsign", ""))))
        shown = rows[:15]
        title = {
            "all": "GLOBAL GEOFS RADAR",
            "mrp": "MRP TRAFFIC",
            "raf": "RAF TRAFFIC",
            "hostile": "HOSTILE-POLICY TAGS",
            "forces": "REGISTERED-FORCE TRAFFIC",
        }[mode]
        embed = discord.Embed(title=f"SENTRY — {title}", colour=0x65FF88)
        embed.description = "\n".join(_line(c) for c in shown) if shown else "No matching fresh contacts in the current snapshot."
        embed.set_footer(text=f"{len(rows)} matching track(s) · {len(_contacts())} stored globally · claimed tags are not verified identities")
        await interaction.response.send_message(embed=embed, view=RadarLinks())

    @app_commands.command(name="sentry_track", description="Find and inspect a live GeoFS contact")
    async def track(self, interaction: discord.Interaction, callsign: str):
        query = callsign.strip().upper()
        if not query:
            return await interaction.response.send_message("Enter a callsign.", ephemeral=True)
        rows = [c for c in _contacts() if query in str(c.get("callsign", "")).upper()]
        rows = sorted(rows, key=_age)
        if not rows:
            return await interaction.response.send_message("No fresh matching live contact.", ephemeral=True)
        if len(rows) == 1:
            return await interaction.response.send_message(embed=_embed_for_contact(rows[0]), view=RadarLinks())
        await interaction.response.send_message(
            "**SENTRY MATCHES**\n" + "\n".join(_line(row) for row in rows[:10]) +
            (f"\n…and {len(rows)-10} more." if len(rows) > 10 else ""),
            view=RadarLinks(),
        )

    @app_commands.command(name="sentry_near", description="Find live GeoFS aircraft near coordinates")
    async def near(self, interaction: discord.Interaction, latitude: float, longitude: float, radius_nm: app_commands.Range[float, 1, 1000] = 100.0, mrp_only: bool = False):
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            return await interaction.response.send_message("Invalid latitude/longitude.", ephemeral=True)
        found = []
        for c in _contacts():
            if mrp_only and not _is_mrp(c):
                continue
            co = c.get("co") or []
            if len(co) < 2:
                continue
            try:
                d = _haversine_nm(latitude, longitude, float(co[0]), float(co[1]))
            except (TypeError, ValueError):
                continue
            if d <= radius_nm:
                found.append((d, c))
        found.sort(key=lambda x: x[0])
        lines = [f"`{d:6.1f} NM` " + _line(c) for d, c in found[:15]]
        title = "MRP " if mrp_only else ""
        await interaction.response.send_message(
            f"**SENTRY — {title}TRAFFIC WITHIN {radius_nm:g} NM**\n" + ("\n".join(lines) if lines else "No matching fresh contacts."),
            view=RadarLinks(),
        )

    @app_commands.command(name="sentry_forces", description="Summarise currently observed MRP force-tag traffic")
    async def forces(self, interaction: discord.Interaction):
        counts = {}
        total = 0
        for c in _contacts():
            cls = _classification(c)
            tag = str(cls.get("tag") or "")
            if not tag:
                continue
            total += 1
            counts[tag] = counts.get(tag, 0) + 1
        rows = sorted(counts.items(), key=lambda x: (-x[1], x[0]))
        text = "\n".join(f"`{tag:<12}` {count}" for tag, count in rows[:25]) or "No recognised force tags in the current snapshot."
        embed = discord.Embed(title="SENTRY — OBSERVED MRP FORCE TRAFFIC", description=text, colour=0x65FF88)
        embed.set_footer(text=f"{total} tagged track(s) · classification by callsign text only")
        await interaction.response.send_message(embed=embed, view=RadarLinks())

    @app_commands.command(name="sentry_map", description="Open the SENTRY global GeoFS world map")
    async def map_link(self, interaction: discord.Interaction):
        await interaction.response.send_message(
            "**SENTRY GLOBAL GEOFS RADAR**\nWorldwide `/map` traffic, MRP-only mode, force filters, live track search and tactical basemaps.",
            view=RadarLinks(),
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(Radar(bot))
