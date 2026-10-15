"""Discord-facing global GeoFS radar command centre."""
import math
import os
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from sentry.headless_probe import headless_probe
from sentry.registry import classify_callsign
from sentry.storage import Store
from sentry.territory import territory_engine

PUBLIC_URL = os.getenv("SENTRY_PUBLIC_URL", "https://raf-sentry.onrender.com").rstrip("/")
ALERT_CHANNEL_ID = int(os.getenv("SENTRY_ALERT_CHANNEL_ID", "0") or 0)
STORE = Store(os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3"))
ESCALATION_LEVELS = (10, 25, 50, 100, 200)


def _ft(value):
    try:
        return round(float(value) * 3.28084)
    except (TypeError, ValueError):
        return 0


def _speed(contact):
    st = contact.get("st") if isinstance(contact.get("st"), dict) else {}
    try:
        speed = float(st.get("as"))
        return round(speed) if math.isfinite(speed) and 0 <= speed <= 5000 else 0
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


def _pilot_key(contact):
    acid = contact.get("account_id")
    if acid not in (None, ""):
        return f"acid:{acid}"
    return f"session:{contact.get('id') or 'unknown'}"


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
    embed.add_field(name="GeoFS account ID", value=f"`{contact.get('account_id') or 'unavailable'}`", inline=True)
    embed.add_field(name="Aircraft", value=f"ID `{contact.get('aircraft', '?')}`", inline=True)
    embed.add_field(name="Altitude", value=f"{_ft(co[2]):,} ft", inline=True)
    embed.add_field(name="Heading", value=f"{_heading(contact):03.0f}°", inline=True)
    embed.add_field(name="Speed", value=f"{_speed(contact):,} kt" if _speed(contact) else "unknown", inline=True)
    if len(co) >= 2:
        try:
            lat, lon = float(co[0]), float(co[1])
            embed.add_field(name="Position", value=f"`{lat:.5f}, {lon:.5f}`", inline=False)
            zone = territory_engine.locate(lat, lon)
            if zone and zone.get("inside"):
                embed.add_field(name="RAF territory", value=f"INSIDE {zone['zone']} · {zone['penetration_nm']:.1f} NM inside border", inline=False)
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
        self.last_samples = {}
        self.last_positions = {}
        self.active_intrusions = {}
        self.presence_loop.start()
        self.monitor_loop.start()

    async def cog_load(self):
        await territory_engine.load()

    def cog_unload(self):
        self.presence_loop.cancel()
        self.monitor_loop.cancel()

    async def _alert_channel(self):
        if not ALERT_CHANNEL_ID:
            return None
        channel = self.bot.get_channel(ALERT_CHANNEL_ID)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(ALERT_CHANNEL_ID)
            except Exception:
                return None
        return channel

    async def _send_scramble(self, contact, zone, intrusion_id, escalation=False):
        channel = await self._alert_channel()
        if channel is None:
            return
        co = contact.get("co") or [0, 0, 0]
        cls = _classification(contact)
        title = "SENTRY SCRAMBLE UPDATE" if escalation else "SENTRY SCRAMBLE CALL — MRP INTRUSION"
        colour = 0xFF9A3C if escalation else 0xFF3B30
        embed = discord.Embed(title=title, colour=colour)
        embed.description = (
            f"**{discord.utils.escape_markdown(str(contact.get('callsign') or 'UNKNOWN')[:64])}** "
            f"({discord.utils.escape_markdown(str(cls.get('tag') or '?'))}) has been observed inside **RAF-controlled territory**.\n"
            "This is an automated GeoFS/GMRP roleplay alert, not combat validation or engagement authority."
        )
        embed.add_field(name="Force", value=discord.utils.escape_markdown(str(cls.get("name") or "Unknown")), inline=True)
        embed.add_field(name="Territory sector", value=str(zone.get("zone") or "unknown"), inline=True)
        embed.add_field(name="Penetration", value=f"**{zone.get('penetration_nm', 0):.1f} NM** inside border", inline=True)
        embed.add_field(name="Altitude", value=f"{_ft(co[2]):,} ft", inline=True)
        embed.add_field(name="Heading", value=f"{_heading(contact):03.0f}°", inline=True)
        embed.add_field(name="Aircraft", value=f"ID `{contact.get('aircraft', '?')}`", inline=True)
        embed.add_field(name="GeoFS account ID", value=f"`{contact.get('account_id') or 'unavailable'}`", inline=True)
        embed.add_field(name="Track", value=f"`{float(co[0]):.5f}, {float(co[1]):.5f}`", inline=True)
        embed.add_field(name="Incident", value=f"#{intrusion_id}", inline=True)
        embed.set_footer(text=f"Territory map {territory_engine.version} · claimed tags are unverified")
        # Ping for every newly detected incursion (including UTP/U).
        # Escalation updates do not re-ping the same ongoing incident.
        # Claimed force tags are not independently verified.
        ping = not escalation
        await channel.send(
            content="@everyone RAF SCRAMBLE — recognised foreign GMRP traffic in RAF territory" if ping else None,
            embed=embed, view=RadarLinks(),
            allowed_mentions=discord.AllowedMentions(everyone=ping, users=False, roles=False, replied_user=False),
        )

    async def _send_exit(self, contact, active):
        channel = await self._alert_channel()
        if channel is None:
            return
        embed = discord.Embed(title="SENTRY — TRACK EXITED RAF TERRITORY", colour=0x65FF88)
        embed.description = f"**{discord.utils.escape_markdown(str(contact.get('callsign') or 'UNKNOWN')[:64])}** is no longer inside the configured RAF geofence."
        embed.add_field(name="Peak penetration", value=f"{active['max_depth']:.1f} NM", inline=True)
        embed.add_field(name="Incident", value=f"#{active['intrusion_id']}", inline=True)
        embed.set_footer(text=f"Territory map {territory_engine.version}")
        await channel.send(embed=embed, view=RadarLinks(), allowed_mentions=discord.AllowedMentions.none())

    @tasks.loop(seconds=5)
    async def monitor_loop(self):
        if not territory_engine.ready:
            return
        now = time.monotonic()
        seen_keys = set()
        for contact in _contacts():
            if _age(contact) > 35:
                continue
            key = _pilot_key(contact)
            sample_id = contact.get("seen")
            if self.last_samples.get(key) == sample_id:
                continue
            self.last_samples[key] = sample_id
            seen_keys.add(key)
            co = contact.get("co") or []
            if len(co) < 3:
                continue
            try:
                lat, lon = float(co[0]), float(co[1])
            except (TypeError, ValueError):
                continue

            prev = self.last_positions.get(key)
            distance = 0.0
            if prev:
                distance = _haversine_nm(prev[0], prev[1], lat, lon)
                if distance > 1000:
                    distance = 0.0
            self.last_positions[key] = (lat, lon)
            cls = _classification(contact)
            STORE.upsert_geofs_pilot(
                key,
                contact.get("account_id"),
                str(contact.get("callsign") or "UNKNOWN"),
                str(cls.get("tag") or ""),
                contact.get("aircraft"),
                lat,
                lon,
                _ft(co[2]),
                _speed(contact),
                distance,
            )

            zone = territory_engine.locate(lat, lon)
            tag_text = str(cls.get("tag") or "").upper()
            own_force = territory_engine.our_force
            mrp_foreign = bool(tag_text) and tag_text != own_force
            active = self.active_intrusions.get(key)

            if mrp_foreign and zone and zone.get("inside"):
                depth = float(zone.get("penetration_nm") or 0.0)
                if not active:
                    intrusion_id = STORE.start_intrusion(
                        key, contact.get("account_id"), str(contact.get("callsign") or "UNKNOWN"), tag_text,
                        own_force, zone.get("zone"), depth, lat, lon, contact.get("aircraft")
                    )
                    active = {"intrusion_id": intrusion_id, "max_depth": depth, "level": 0, "last_seen": now}
                    self.active_intrusions[key] = active
                    await self._send_scramble(contact, zone, intrusion_id, escalation=False)
                else:
                    active["last_seen"] = now
                    active["max_depth"] = max(active["max_depth"], depth)
                    STORE.update_intrusion_depth(active["intrusion_id"], key, depth)
                    level = max((n for n in ESCALATION_LEVELS if depth >= n), default=0)
                    if level > active["level"]:
                        active["level"] = level
                        await self._send_scramble(contact, zone, active["intrusion_id"], escalation=True)
            elif active:
                STORE.end_intrusion(active["intrusion_id"])
                await self._send_exit(contact, active)
                self.active_intrusions.pop(key, None)

        # If a track disappears while inside, keep the incident open briefly, then close it as TRACK LOST.
        for key, active in list(self.active_intrusions.items()):
            if key in seen_keys:
                continue
            if now - active.get("last_seen", now) > 45:
                STORE.end_intrusion(active["intrusion_id"])
                self.active_intrusions.pop(key, None)

    @monitor_loop.before_loop
    async def before_monitor_loop(self):
        await self.bot.wait_until_ready()

    @tasks.loop(seconds=60)
    async def presence_loop(self):
        s = headless_probe.status()
        tracks = s.get("contacts", 0)
        if _feed_live(s):
            mrp = sum(1 for c in _contacts() if _is_mrp(c))
            incurs = len(self.active_intrusions)
            name = f"{tracks} tracks · {mrp} MRP" + (f" · {incurs} INCURSION" if incurs else "")
            await self.bot.change_presence(status=discord.Status.online, activity=discord.Activity(type=discord.ActivityType.watching, name=name))
        else:
            await self.bot.change_presence(status=discord.Status.idle, activity=discord.Game(name="SENTRY feed reconnecting"))

    @presence_loop.before_loop
    async def before_presence_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="sentry_satellite", description="Show global GeoFS collection health")
    async def satellite(self, interaction: discord.Interaction):
        s = headless_probe.status()
        live = _feed_live(s)
        embed = discord.Embed(title="SENTRY SATELLITE — GLOBAL FEED STATUS", colour=0x65FF88 if live else 0xFF5757)
        embed.description = "Worldwide GeoFS traffic comes from the broad `/map` snapshot."
        embed.add_field(name="Global feed", value=f"**{s.get('map_state', s.get('state', '?'))}**", inline=True)
        embed.add_field(name="Stored tracks", value=str(s.get("contacts", 0)), inline=True)
        embed.add_field(name="Snapshot users", value=str(s.get("map_user_count", s.get("server_user_count", "?"))), inline=True)
        embed.add_field(name="Territory engine", value="ready" if territory_engine.ready else f"error: {territory_engine.last_error or '?'}", inline=False)
        embed.add_field(name="Territory map", value=territory_engine.version, inline=True)
        embed.add_field(name="Active incursions", value=str(len(self.active_intrusions)), inline=True)
        await interaction.response.send_message(embed=embed, view=RadarLinks(), ephemeral=True)

    @app_commands.command(name="sentry_radar", description="Show the current global GeoFS radar picture")
    @app_commands.choices(scope=[
        app_commands.Choice(name="All GeoFS traffic", value="all"), app_commands.Choice(name="MRP traffic only", value="mrp"),
        app_commands.Choice(name="RAF only", value="raf"), app_commands.Choice(name="Hostile-policy tags", value="hostile"),
        app_commands.Choice(name="Registered forces", value="forces")])
    async def radar(self, interaction: discord.Interaction, scope: app_commands.Choice[str] | None = None):
        s = headless_probe.status()
        if not _feed_live(s):
            return await interaction.response.send_message(f"Global radar feed is not live (`{s.get('map_state', s.get('state', '?'))}`).", ephemeral=True)
        mode = scope.value if scope else "all"; rows = _contacts()
        if mode == "mrp": rows = [c for c in rows if _is_mrp(c)]
        elif mode == "raf": rows = [c for c in rows if _category(c) == "RAF"]
        elif mode == "hostile": rows = [c for c in rows if _category(c) == "HOSTILE"]
        elif mode == "forces": rows = [c for c in rows if _category(c) in {"RAF", "FORCE", "HOSTILE", "AMBIGUOUS"}]
        rows = sorted(rows, key=lambda c: (_age(c), str(c.get("callsign", ""))))
        shown = rows[:15]
        title = {"all":"GLOBAL GEOFS RADAR","mrp":"MRP TRAFFIC","raf":"RAF TRAFFIC","hostile":"HOSTILE-POLICY TAGS","forces":"REGISTERED-FORCE TRAFFIC"}[mode]
        embed = discord.Embed(title=f"SENTRY — {title}", colour=0x65FF88)
        embed.description = "\n".join(_line(c) for c in shown) if shown else "No matching fresh contacts in the current snapshot."
        embed.set_footer(text=f"{len(rows)} matching track(s) · {len(_contacts())} stored globally · claimed tags are not verified identities")
        await interaction.response.send_message(embed=embed, view=RadarLinks())

    @app_commands.command(name="sentry_track", description="Find and inspect a live GeoFS contact")
    async def track(self, interaction: discord.Interaction, callsign: str):
        query = callsign.strip().upper(); rows = [c for c in _contacts() if query in str(c.get("callsign", "")).upper()]; rows = sorted(rows, key=_age)
        if not rows: return await interaction.response.send_message("No fresh matching live contact.", ephemeral=True)
        if len(rows) == 1: return await interaction.response.send_message(embed=_embed_for_contact(rows[0]), view=RadarLinks())
        await interaction.response.send_message("**SENTRY MATCHES**\n" + "\n".join(_line(row) for row in rows[:10]), view=RadarLinks())

    @app_commands.command(name="sentry_pilotstats", description="Show automatically learned statistics for a GeoFS pilot/account")
    async def pilotstats(self, interaction: discord.Interaction, query: str):
        row = STORE.geofs_pilot(query)
        if not row:
            return await interaction.response.send_message("No learned GeoFS pilot profile matches that account ID/callsign yet.", ephemeral=True)
        key, acid, first_seen, last_seen, sightings, aliases, callsign, force, aircraft, max_alt, max_speed, distance_nm, intrusions, max_pen = row
        embed = discord.Embed(title=f"SENTRY PILOT PROFILE — {callsign or key}", colour=0x61C8FF)
        embed.add_field(name="GeoFS account ID", value=f"`{acid or 'unavailable'}`", inline=True)
        embed.add_field(name="Current/last force tag", value=force or "unknown", inline=True)
        embed.add_field(name="Last aircraft", value=aircraft or "unknown", inline=True)
        embed.add_field(name="First observed", value=first_seen, inline=True)
        embed.add_field(name="Last observed", value=last_seen, inline=True)
        embed.add_field(name="Samples", value=f"{sightings:,}", inline=True)
        embed.add_field(name="Observed distance", value=f"{distance_nm:,.0f} NM", inline=True)
        embed.add_field(name="Max altitude", value=f"{max_alt:,} ft", inline=True)
        embed.add_field(name="Max airspeed field", value=f"{max_speed:,} kt" if max_speed else "unknown", inline=True)
        embed.add_field(name="RAF-territory incursions", value=str(intrusions), inline=True)
        embed.add_field(name="Max penetration", value=f"{max_pen:.1f} NM", inline=True)
        alias_list = [a for a in str(aliases or "").split("|") if a]
        embed.add_field(name="Observed callsigns", value=", ".join(alias_list[-12:]) or "none", inline=False)
        embed.set_footer(text="Automatically observed telemetry; statistics may contain simulator noise and do not verify identity.")
        await interaction.response.send_message(embed=embed, view=RadarLinks())

    @app_commands.command(name="sentry_intrusions", description="Show recent automatic RAF-territory intrusion detections")
    async def intrusions(self, interaction: discord.Interaction):
        rows = STORE.recent_intrusions(12)
        if not rows:
            return await interaction.response.send_message("No recorded automatic incursions yet.", ephemeral=True)
        lines = []
        for iid, callsign, tag, territory, zone, depth, entered, exited in rows:
            state = "CLOSED" if exited else "ACTIVE"
            lines.append(f"`#{iid:<4}` **{discord.utils.escape_markdown(callsign)}** [{tag or '?'}] · {zone or territory} · {depth:.1f} NM · {state}")
        await interaction.response.send_message("**SENTRY — RECENT TERRITORY INCURSIONS**\n" + "\n".join(lines), view=RadarLinks())

    @app_commands.command(name="sentry_territory", description="Show current RAF territory geofence configuration")
    async def territory(self, interaction: discord.Interaction):
        config = territory_engine.config.get("territories", {}).get(territory_engine.our_force, {})
        embed = discord.Embed(title="SENTRY — RAF TERRITORY GEOFENCE", colour=0x61C8FF)
        embed.add_field(name="Map version", value=territory_engine.version, inline=True)
        embed.add_field(name="Our force", value=territory_engine.our_force, inline=True)
        embed.add_field(name="Engine", value="READY" if territory_engine.ready else "DEGRADED", inline=True)
        embed.add_field(name="Configured country sectors", value=", ".join(config.get("countries", [])) or "none", inline=False)
        embed.add_field(name="Custom split-territory polygons", value=str(len(config.get("custom_polygons", []))), inline=True)
        embed.add_field(name="Active incursions", value=str(len(self.active_intrusions)), inline=True)
        embed.set_footer(text="Update data/mrp_territories.json whenever the official GMRP territory map changes.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="sentry_territories", description="List RAF countries from the current GMRP geofence")
    async def territories(self, interaction: discord.Interaction):
        if not territory_engine.ready:
            return await interaction.response.send_message("Territory data is not ready.", ephemeral=True)
        countries = territory_engine._countries_for(territory_engine.our_force)
        if not countries:
            return await interaction.response.send_message("No RAF countries identified.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        for offset in range(0, len(countries), 35):
            section = countries[offset:offset + 35]
            message = "**RAF TERRITORIES** (" + str(len(countries)) + " countries)\n"
            message += "\n".join(str(offset + i + 1) + ". " + discord.utils.escape_markdown(name) for i, name in enumerate(section))
            message += "\n*Inferred from approximate GMRP map shading; national borders used.*"
            await interaction.followup.send(message[:1900], ephemeral=True)

    @app_commands.command(name="sentry_near", description="Find live GeoFS aircraft near coordinates")
    async def near(self, interaction: discord.Interaction, latitude: float, longitude: float, radius_nm: app_commands.Range[float, 1, 1000] = 100.0, mrp_only: bool = False):
        if not (-90 <= latitude <= 90 and -180 <= longitude <= 180): return await interaction.response.send_message("Invalid latitude/longitude.", ephemeral=True)
        found=[]
        for c in _contacts():
            if mrp_only and not _is_mrp(c): continue
            co=c.get("co") or []
            if len(co)<2: continue
            try:d=_haversine_nm(latitude,longitude,float(co[0]),float(co[1]))
            except (TypeError,ValueError):continue
            if d<=radius_nm:found.append((d,c))
        found.sort(key=lambda x:x[0]); lines=[f"`{d:6.1f} NM` "+_line(c) for d,c in found[:15]]
        await interaction.response.send_message(f"**SENTRY — {'MRP ' if mrp_only else ''}TRAFFIC WITHIN {radius_nm:g} NM**\n"+("\n".join(lines) if lines else "No matching fresh contacts."),view=RadarLinks())

    @app_commands.command(name="sentry_forces", description="Summarise currently observed MRP force-tag traffic")
    async def forces(self, interaction: discord.Interaction):
        counts={};total=0
        for c in _contacts():
            tag=str(_classification(c).get("tag") or "")
            if not tag:continue
            total+=1;counts[tag]=counts.get(tag,0)+1
        text="\n".join(f"`{tag:<12}` {count}" for tag,count in sorted(counts.items(),key=lambda x:(-x[1],x[0]))[:25]) or "No recognised force tags in the current snapshot."
        embed=discord.Embed(title="SENTRY — OBSERVED MRP FORCE TRAFFIC",description=text,colour=0x65FF88);embed.set_footer(text=f"{total} tagged track(s) · classification by callsign text only")
        await interaction.response.send_message(embed=embed,view=RadarLinks())

    @app_commands.command(name="sentry_map", description="Open the SENTRY global GeoFS world map")
    async def map_link(self, interaction: discord.Interaction):
        await interaction.response.send_message("**SENTRY GLOBAL GEOFS RADAR**\nWorldwide `/map` traffic, MRP-only mode, force filters, live tracking, territory geofencing and automatic scramble alerts.",view=RadarLinks(),ephemeral=True)


async def setup(bot):
    await bot.add_cog(Radar(bot))
