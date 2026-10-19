"""RAF SENTRY strategic intelligence and operational memory.

SENTRY intentionally complements, rather than duplicates, a dedicated scramble
tracker.  These commands focus on aggregate activity, baselines, anomalies,
collection reliability, post-event reconstruction and staff-authored lessons.
"""
import math
from collections import Counter

import discord
from discord import app_commands
from discord.ext import commands, tasks

from sentry.headless_probe import headless_probe
from sentry.registry import classify_callsign
from sentry.strategic_store import OUR_FORCE, strategic_store, summarise_contacts
from sentry.territory import territory_engine


def contacts():
    return list(headless_probe.contacts.values())


def category(c):
    d = classify_callsign(str(c.get("callsign") or ""))
    return str(d.get("name") or d.get("tag") or "Unclassified")[:50]


def coordinates(c):
    co = c.get("co") or []
    try:
        lat, lon = float(co[0]), float(co[1])
        if math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180:
            return lat, lon
    except (TypeError, ValueError, IndexError):
        pass
    return None


def distance_nm(a, b, c, d):
    p1, p2 = math.radians(a), math.radians(c)
    dp = math.radians(c - a)
    dl = math.radians((d - b + 180) % 360 - 180)
    x = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 3440.065 * 2 * math.asin(min(1, math.sqrt(x)))


def line(c):
    cs = discord.utils.escape_markdown(str(c.get("callsign") or "UNKNOWN")[:48])
    return f"{cs} · {category(c)} · AC {str(c.get('aircraft') or '?')[:12]}"


def _feed_live():
    s = headless_probe.status()
    return s.get("map_state") == "connected" or s.get("state") in {"connected", "global_map_connected"}


def _tag_counts(cs):
    counts = Counter()
    for c in cs:
        tag = str(classify_callsign(str(c.get("callsign") or "")).get("tag") or "").upper()
        if tag:
            counts[tag] += 1
    return counts


def _confidence_text(reliability):
    coverage = float(reliability.get("coverage_pct") or 0)
    live = float(reliability.get("feed_live_pct") or 0)
    samples = int(reliability.get("samples") or 0)
    if samples < 6:
        return "LIMITED — insufficient historical samples"
    score = min(coverage, live)
    if score >= 98:
        return "HIGH"
    if score >= 90:
        return "GOOD"
    if score >= 70:
        return "MODERATE"
    return "LOW — collection gaps materially affect the picture"


def _memory_lines(rows):
    if not rows:
        return "No matching operational memory."
    out = []
    for r in rows[:10]:
        title = discord.utils.escape_markdown(str(r["title"])[:70])
        summary = discord.utils.escape_mentions(discord.utils.escape_markdown(str(r["summary"])[:150]))
        out.append(f"`#{r['id']}` **{r['category']} · {title}** — {summary}")
    return "\n".join(out)[:1900]


class Briefings(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.intel_capture_loop.start()

    def cog_unload(self):
        self.intel_capture_loop.cancel()

    @tasks.loop(seconds=300)
    async def intel_capture_loop(self):
        status = headless_probe.status()
        strategic_store.capture(contacts(), territory_engine, status)

    @intel_capture_loop.before_loop
    async def before_intel_capture_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="sentry_sitrep", description="Live worldwide GeoFS situation report with historical context")
    async def sitrep(self, interaction: discord.Interaction):
        cs = contacts()
        if not cs:
            return await interaction.response.send_message("No live GeoFS contacts available.", ephemeral=True)
        groups = Counter(category(c) for c in cs)
        summary = summarise_contacts(cs, territory_engine)
        anomalies = strategic_store.detect_anomalies(summary["force_counts"], days=7)
        rel = strategic_store.reliability(24)
        e = discord.Embed(
            title="RAF SENTRY — GLOBAL INTELLIGENCE SITREP",
            color=0x61C8FF,
            description=(
                f"**{len(cs):,}** live contacts observed · **{summary['recognised_tracks']}** recognised MRP · "
                f"**{summary['foreign_inside_raf']}** foreign-tagged tracks inside configured RAF territory.\n"
                "Force classifications come from claimed callsign tags, not verified membership or intent."
            ),
        )
        e.add_field(
            name="Force distribution",
            value="\n".join(f"**{discord.utils.escape_markdown(k)}**: {v}" for k, v in groups.most_common(10))[:1024] or "None",
            inline=False,
        )
        if anomalies:
            e.add_field(
                name="Activity deviations vs 7-day baseline",
                value="\n".join(
                    f"**[{a['tag']}] {a['label']}** — {a['current']} now vs {a['mean']:.1f} baseline avg"
                    for a in anomalies[:6]
                )[:1024],
                inline=False,
            )
        else:
            e.add_field(name="Activity deviations", value="No statistically notable force surge detected with the available baseline.", inline=False)
        e.add_field(name="Collection confidence", value=_confidence_text(rel), inline=True)
        e.add_field(name="24h feed-live samples", value=f"{rel['feed_live_pct']:.1f}%", inline=True)
        e.set_footer(text="Observational intelligence. Anomaly does not mean hostility or intent.")
        await interaction.response.send_message(embed=e)

    @app_commands.command(name="sentry_intel", description="Strategic force activity, territorial pressure and anomalies")
    async def intel(self, interaction: discord.Interaction):
        cs = contacts()
        summary = summarise_contacts(cs, territory_engine)
        activity = strategic_store.activity_summary(24)
        anomalies = strategic_store.detect_anomalies(summary["force_counts"], days=7)
        sectors = strategic_store.recent_sector_pressure(6)
        rel = activity.get("reliability") or strategic_store.reliability(24)

        e = discord.Embed(title="RAF SENTRY — STRATEGIC INTELLIGENCE PICTURE", color=0x65FF88 if _feed_live() else 0xFFB347)
        e.description = (
            f"Current picture: **{summary['total_tracks']}** tracks · **{summary['foreign_tracks']}** recognised foreign-force tracks · "
            f"**{summary['foreign_inside_raf']}** inside RAF territory.\n"
            f"Assessment confidence: **{_confidence_text(rel)}**"
        )
        if activity.get("samples"):
            e.add_field(
                name="24-hour activity",
                value=(
                    f"Average global tracks: **{activity['avg_tracks']}**\n"
                    f"Peak global tracks: **{activity['peak_tracks']}**\n"
                    f"Average recognised foreign: **{activity['avg_foreign']}**\n"
                    f"Peak recognised foreign: **{activity['peak_foreign']}**"
                ),
                inline=True,
            )
        top_now = [(t, n) for t, n in sorted(summary["force_counts"].items(), key=lambda x: (-x[1], x[0])) if t != "UNTAGGED"]
        e.add_field(
            name="Current force concentration",
            value="\n".join(f"[{t}] **{n}**" for t, n in top_now[:10]) or "No recognised force tags",
            inline=True,
        )
        e.add_field(
            name="Detected anomalies",
            value="\n".join(f"**[{a['tag']}] {a['severity']}** · {a['current']} now / {a['mean']:.1f} avg" for a in anomalies[:8]) or "No significant surge detected",
            inline=False,
        )
        e.add_field(
            name="RAF sector pressure — last 6h",
            value="\n".join(f"**{discord.utils.escape_markdown(s['sector'])}** · peak {s['peak_foreign']} · avg {s['avg_foreign']}" for s in sectors[:6]) or "No recorded foreign presence in RAF sectors",
            inline=False,
        )
        e.set_footer(text="SENTRY reports deviations and pressure, not intent. Dedicated tracker remains responsible for scrambles.")
        await interaction.response.send_message(embed=e)

    @app_commands.command(name="sentry_anomalies", description="Show force activity that deviates from SENTRY's historical baseline")
    async def anomalies(self, interaction: discord.Interaction):
        summary = summarise_contacts(contacts(), territory_engine)
        found = strategic_store.detect_anomalies(summary["force_counts"], days=7)
        if not found:
            return await interaction.response.send_message(
                "**SENTRY ANOMALY WATCH**\nNo statistically notable recognised-force surge is visible against the available 7-day baseline. "
                "A quiet result can also mean the historical baseline is still too small.", ephemeral=True
            )
        lines = []
        for a in found[:12]:
            lines.append(
                f"**[{a['tag']}] {a['severity']} · {a['label']}** — **{a['current']} now** · baseline avg {a['mean']:.2f} · "
                f"95th percentile {a['p95']:.1f} · historical max {a['max']} · n={a['samples']}"
            )
        await interaction.response.send_message(
            "**RAF SENTRY — ACTIVITY ANOMALIES**\n" + "\n".join(lines) + "\n\nAnomaly = unusual activity volume, not evidence of hostile intent.",
            ephemeral=True,
        )

    @app_commands.command(name="sentry_force_trend", description="Compare a force tag with its recent and historical activity")
    async def force_trend(self, interaction: discord.Interaction, tag: str):
        tag = tag.strip().upper().strip("[]")[:24]
        if not tag or not tag.replace("-", "").isalnum():
            return await interaction.response.send_message("Use a valid force tag such as UK, USA or UTP.", ephemeral=True)
        current = _tag_counts(contacts()).get(tag, 0)
        h1 = strategic_store.force_window(tag, 1)
        h24 = strategic_store.force_window(tag, 24)
        d7 = strategic_store.force_baseline(tag, 7)
        e = discord.Embed(title=f"SENTRY FORCE TREND — [{tag}]", color=0x61C8FF)
        e.add_field(name="Now", value=f"**{current}** observed", inline=True)
        e.add_field(name="Last hour", value=f"avg **{h1['mean']}** · max **{h1['max']}** · present {h1['present_pct']}%", inline=True)
        e.add_field(name="Last 24 hours", value=f"avg **{h24['mean']}** · max **{h24['max']}** · present {h24['present_pct']}%", inline=True)
        e.add_field(
            name="7-day baseline",
            value=f"avg **{d7['mean']}** · median **{d7['median']}** · p95 **{d7['p95']}** · max **{d7['max']}** · {d7['samples']} samples",
            inline=False,
        )
        if d7["samples"] < 12:
            e.add_field(name="Confidence", value="Insufficient historical samples for strong conclusions.", inline=False)
        e.set_footer(text="Claimed callsign-tag activity only; not verified affiliation.")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="sentry_daily_brief", description="24-hour RAF intelligence briefing from measured activity")
    async def daily_brief(self, interaction: discord.Interaction):
        activity = strategic_store.activity_summary(24)
        intrusions = strategic_store.intrusion_summary(24)
        rel = activity.get("reliability") or strategic_store.reliability(24)
        e = discord.Embed(title="RAF SENTRY — 24-HOUR INTELLIGENCE BRIEF", color=0x65FF88)
        if not activity.get("samples"):
            e.description = "SENTRY does not yet have enough strategic snapshots for a 24-hour briefing."
        else:
            e.description = (
                f"Measured collection confidence: **{_confidence_text(rel)}** · snapshot coverage **{rel['coverage_pct']:.1f}%** · "
                f"feed-live **{rel['feed_live_pct']:.1f}%**."
            )
            e.add_field(
                name="Global activity",
                value=f"Average **{activity['avg_tracks']}** tracks · peak **{activity['peak_tracks']}**\nRecognised foreign avg **{activity['avg_foreign']}** · peak **{activity['peak_foreign']}**",
                inline=False,
            )
            e.add_field(
                name="Most active force tags",
                value="\n".join(f"[{tag}] peak **{peak}**" for tag, peak in activity.get("force_peaks", [])[:10]) or "No recognised force data",
                inline=True,
            )
            e.add_field(
                name="RAF-territory events",
                value=f"**{intrusions['total']}** recorded foreign-tagged entries\nPeak simultaneous foreign presence: **{activity['peak_foreign_inside_raf']}**",
                inline=True,
            )
            if intrusions["groups"]:
                e.add_field(
                    name="Entry concentration",
                    value="\n".join(
                        f"[{g['force_tag']}] {discord.utils.escape_markdown(g['zone'])}: {g['n']} entries · max {float(g['max_depth'] or 0):.1f} NM"
                        for g in intrusions["groups"][:7]
                    )[:1024],
                    inline=False,
                )
        e.set_footer(text="Automated factual briefing. No intent or combat outcome is inferred.")
        await interaction.response.send_message(embed=e)

    @app_commands.command(name="sentry_reliability", description="Measured SENTRY collection reliability from historical samples")
    async def reliability(self, interaction: discord.Interaction):
        r24 = strategic_store.reliability(24)
        r168 = strategic_store.reliability(168)
        e = discord.Embed(title="RAF SENTRY — COLLECTION RELIABILITY", color=0x65FF88 if _feed_live() else 0xFFB347)
        e.description = "Measured from SENTRY's own scheduled strategic snapshots; this is not a claimed SLA."
        e.add_field(name="Last 24h", value=f"Coverage **{r24['coverage_pct']:.1f}%**\nFeed-live **{r24['feed_live_pct']:.1f}%**\nSamples **{r24['samples']}**", inline=True)
        e.add_field(name="Last 7d", value=f"Coverage **{r168['coverage_pct']:.1f}%**\nFeed-live **{r168['feed_live_pct']:.1f}%**\nSamples **{r168['samples']}**", inline=True)
        e.add_field(name="Current source", value=headless_probe.status().get("map_state", "unknown").upper(), inline=True)
        e.add_field(name="Assessment", value=_confidence_text(r24), inline=False)
        e.set_footer(text="This command exists specifically so RAF can compare SENTRY against the long-running tracker using evidence.")
        await interaction.response.send_message(embed=e)

    @app_commands.command(name="sentry_after_action", description="Reconstruct aggregate activity for a recent operational window")
    async def after_action(self, interaction: discord.Interaction, hours: app_commands.Range[int, 1, 168] = 6):
        activity = strategic_store.activity_summary(hours)
        intrusions = strategic_store.intrusion_summary(hours)
        sectors = strategic_store.recent_sector_pressure(hours)
        rel = activity.get("reliability") or strategic_store.reliability(hours)
        e = discord.Embed(title=f"RAF SENTRY — AFTER-ACTION WINDOW · {hours}H", color=0x61C8FF)
        if not activity.get("samples"):
            e.description = "No strategic snapshots are available for that window."
        else:
            e.description = f"Collection confidence: **{_confidence_text(rel)}** · {activity['samples']} strategic snapshots."
            e.add_field(name="Traffic", value=f"avg {activity['avg_tracks']} · peak **{activity['peak_tracks']}**\nforeign avg {activity['avg_foreign']} · peak **{activity['peak_foreign']}**", inline=True)
            e.add_field(name="RAF-territory entries", value=f"**{intrusions['total']}** recorded", inline=True)
            e.add_field(
                name="Force peaks",
                value="\n".join(f"[{tag}] **{peak}**" for tag, peak in activity.get("force_peaks", [])[:8]) or "None",
                inline=True,
            )
            e.add_field(
                name="Highest sector pressure",
                value="\n".join(f"{discord.utils.escape_markdown(s['sector'])}: peak **{s['peak_foreign']}**" for s in sectors[:6]) or "No recorded pressure",
                inline=False,
            )
            if intrusions["groups"]:
                e.add_field(
                    name="Entry groups",
                    value="\n".join(f"[{g['force_tag']}] {g['zone']} · {g['n']} · max {float(g['max_depth'] or 0):.1f} NM" for g in intrusions["groups"][:8])[:1024],
                    inline=False,
                )
        e.set_footer(text="Aggregate reconstruction from observed telemetry; not a combat-validation record.")
        await interaction.response.send_message(embed=e, ephemeral=True)

    @app_commands.command(name="sentry_memory_add", description="Staff: add an operation, incident, decision or lesson to RAF memory")
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.choices(category=[
        app_commands.Choice(name="Operation", value="OPERATION"),
        app_commands.Choice(name="Patrol", value="PATROL"),
        app_commands.Choice(name="Exercise", value="EXERCISE"),
        app_commands.Choice(name="Incident", value="INCIDENT"),
        app_commands.Choice(name="Decision", value="DECISION"),
        app_commands.Choice(name="Lesson", value="LESSON"),
    ])
    async def memory_add(
        self,
        interaction: discord.Interaction,
        category: app_commands.Choice[str],
        title: str,
        summary: str,
        outcome: str = "",
        lessons: str = "",
        tags: str = "",
    ):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        memory_id = strategic_store.add_memory(
            interaction.guild_id, category.value, title, summary, outcome, lessons, tags, interaction.user.id
        )
        await interaction.response.send_message(f"Operational memory **#{memory_id}** stored as **{category.value}**.", ephemeral=True)

    @app_commands.command(name="sentry_memory_recent", description="Show recent RAF operational memory")
    async def memory_recent(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 20] = 10):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        rows = strategic_store.recent_memory(interaction.guild_id, limit)
        await interaction.response.send_message("**RAF SENTRY — OPERATIONAL MEMORY**\n" + _memory_lines(rows), ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sentry_memory_search", description="Search RAF operations, incidents, decisions and lessons")
    async def memory_search(self, interaction: discord.Interaction, query: str, limit: app_commands.Range[int, 1, 20] = 10):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        rows = strategic_store.search_memory(interaction.guild_id, query, limit)
        await interaction.response.send_message(
            f"**RAF SENTRY MEMORY SEARCH — {discord.utils.escape_markdown(query[:80])}**\n" + _memory_lines(rows),
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="sentry_sector", description="List live traffic within a geographic sector")
    async def sector(
        self,
        interaction: discord.Interaction,
        latitude: app_commands.Range[float, -90, 90],
        longitude: app_commands.Range[float, -180, 180],
        radius_nm: app_commands.Range[float, 1, 500] = 100,
    ):
        found = []
        for c in contacts():
            p = coordinates(c)
            if p:
                d = distance_nm(latitude, longitude, *p)
                if d <= radius_nm:
                    found.append((d, c))
        found.sort(key=lambda x: x[0])
        msg = f"**SENTRY SECTOR — {latitude:.3f}, {longitude:.3f} · {radius_nm:g} NM**\n{len(found)} observed contacts\n"
        msg += "\n".join(f"`{d:.1f} NM` {line(c)}" for d, c in found[:15]) or "No observed traffic."
        if len(found) > 15:
            msg += f"\n…and {len(found) - 15} additional contacts."
        await interaction.response.send_message(msg[:1950], ephemeral=True)

    @app_commands.command(name="sentry_force_compare", description="Compare two force callsign tags in live GeoFS traffic")
    async def compare(self, interaction: discord.Interaction, first_tag: str, second_tag: str):
        tags = [first_tag.strip().upper().strip("[]"), second_tag.strip().upper().strip("[]")]
        if not all(1 <= len(t) <= 12 and t.replace("-", "").isalnum() for t in tags):
            return await interaction.response.send_message("Use two valid callsign tags (for example UK and USA).", ephemeral=True)
        counts = []
        for tag in tags:
            matches = [c for c in contacts() if str(classify_callsign(str(c.get("callsign") or "")).get("tag") or "").upper() == tag]
            counts.append(matches)
        e = discord.Embed(title="SENTRY — FORCE TAG COMPARISON", color=0x61C8FF)
        for tag, match in zip(tags, counts):
            baseline = strategic_store.force_baseline(tag, 7)
            e.add_field(
                name=f"[{tag}] — {len(match)} now",
                value=("\n".join(line(c) for c in match[:4])[:700] or "No live contacts") + f"\n7d avg: **{baseline['mean']}** · p95: **{baseline['p95']}**",
                inline=True,
            )
        e.set_footer(text="Tag counts are observational; tags are not proof of verified affiliation.")
        await interaction.response.send_message(embed=e)

    @app_commands.command(name="sentry_airspace_alert", description="Draft a staff-only live airspace traffic advisory")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def alert(
        self,
        interaction: discord.Interaction,
        latitude: app_commands.Range[float, -90, 90],
        longitude: app_commands.Range[float, -180, 180],
        radius_nm: app_commands.Range[float, 1, 500] = 50,
    ):
        found = []
        for c in contacts():
            p = coordinates(c)
            if p and distance_nm(latitude, longitude, *p) <= radius_nm:
                found.append(c)
        groups = Counter(category(c) for c in found)
        e = discord.Embed(
            title="RAF SENTRY — AIRSPACE ADVISORY",
            color=0xFFC857,
            description=f"Observed **{len(found)}** contacts within **{radius_nm:g} NM** of {latitude:.3f}, {longitude:.3f}.",
        )
        e.add_field(name="Observed classifications", value="\n".join(f"{k}: {v}" for k, v in groups.most_common(8))[:1024] or "No traffic", inline=False)
        e.set_footer(text="Staff-only draft. No automatic threat determination or announcement.")
        await interaction.response.send_message(embed=e, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Briefings(bot))
