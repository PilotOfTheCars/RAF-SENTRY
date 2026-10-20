"""Discord-side intelligence records. Manual/assessed data only until a verified collector exists."""
import os
import discord
from discord import app_commands
from discord.ext import commands
from sentry.registry import classify_callsign
from sentry.storage import Store

store = Store(os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3"))
VALID_STATES = ("OBSERVED", "ASSESSED", "OFFICIALLY_VALIDATED")


def staff(interaction: discord.Interaction) -> bool:
    return interaction.guild is not None and interaction.user.guild_permissions.manage_guild


class Intelligence(commands.Cog):
    def __init__(self, bot): self.bot = bot

    @app_commands.command(name="sentry_pilot", description="Show a pilot/callsign intelligence profile")
    async def pilot(self, interaction: discord.Interaction, callsign: str):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        profile = store.pilot_profile(interaction.guild_id, callsign)
        tag = classify_callsign(callsign)
        if not profile:
            return await interaction.response.send_message(
                f"**{discord.utils.escape_markdown(callsign[:64])}** — {tag['name']} / {tag['status']}\nNo stored intelligence profile. Tag classification is not identity verification.")
        await interaction.response.send_message(
            f"**SENTRY INTELLIGENCE PROFILE — {discord.utils.escape_markdown(profile[0])}**\n"
            f"Force: {discord.utils.escape_markdown(profile[1] or tag['name'])}\n"
            f"Assessment: {discord.utils.escape_markdown(profile[2] or 'UNASSESSED')}\n"
            f"Notes: {discord.utils.escape_mentions(discord.utils.escape_markdown(profile[3] or 'None'))}\n"
            f"Recorded events: {store.event_count(interaction.guild_id, callsign)}\n"
            "Stored records may be manual or assessed; use /sentry_events for provenance.")

    @app_commands.command(name="sentry_profile_set", description="Create/update a pilot intelligence profile")
    @app_commands.check(staff)
    async def profile_set(self, interaction: discord.Interaction, callsign: str, force: str = "", assessment: str = "", notes: str = ""):
        if not callsign.strip() or len(callsign) > 64:
            return await interaction.response.send_message("Invalid callsign.", ephemeral=True)
        store.set_pilot_profile(interaction.guild_id, callsign, force[:64], assessment[:80], notes[:700])
        await interaction.response.send_message("Intelligence profile updated.", ephemeral=True)

    @app_commands.command(name="sentry_event", description="Record an intelligence/GMRP event")
    @app_commands.check(staff)
    @app_commands.choices(state=[app_commands.Choice(name=s, value=s) for s in VALID_STATES])
    async def event(self, interaction: discord.Interaction, callsign: str, event_type: str, summary: str, state: app_commands.Choice[str]):
        event_id = store.add_event(interaction.guild_id, callsign, event_type[:40], summary[:700], state.value, interaction.user.id)
        await interaction.response.send_message(
            f"SENTRY event #{event_id} recorded as **{state.value}**. "
            "OFFICIALLY_VALIDATED must only be used for a result actually validated through the applicable GMRP process.", ephemeral=True)

    @app_commands.command(name="sentry_events", description="Show recent events for a callsign")
    async def events(self, interaction: discord.Interaction, callsign: str):
        if not interaction.guild_id:
            return await interaction.response.send_message("Server only.", ephemeral=True)
        rows = store.events(interaction.guild_id, callsign, 10)
        if not rows:
            return await interaction.response.send_message("No stored events for that callsign.", ephemeral=True)
        lines = [f"#{r[0]} **{r[1]}** [{r[2]}] — {discord.utils.escape_mentions(r[3][:140])}" for r in rows]
        await interaction.response.send_message("**SENTRY EVENT HISTORY**\n" + "\n".join(lines))

    @app_commands.command(name="sentry_note", description="Add a staff intelligence note to a callsign")
    @app_commands.check(staff)
    async def note(self, interaction: discord.Interaction, callsign: str, note: str):
        nid = store.add_note(interaction.guild_id, callsign, interaction.user.id, note[:700])
        await interaction.response.send_message(f"Intelligence note #{nid} stored.", ephemeral=True)

    @app_commands.command(name="sentry_notes", description="Show staff intelligence notes for a callsign")
    @app_commands.check(staff)
    async def notes(self, interaction: discord.Interaction, callsign: str):
        rows = store.notes(interaction.guild_id, callsign, 10)
        text = "\n".join(f"#{r[0]} by <@{r[1]}> — {discord.utils.escape_mentions(r[2][:150])}" for r in rows) or "No notes."
        await interaction.response.send_message("**SENTRY STAFF NOTES**\n" + text, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="sentry_gmrp", description="GMRP operational reminder by topic")
    @app_commands.choices(topic=[
        app_commands.Choice(name="missiles", value="missiles"), app_commands.Choice(name="guns", value="guns"),
        app_commands.Choice(name="damage", value="damage"), app_commands.Choice(name="evidence", value="evidence"),
        app_commands.Choice(name="automation", value="automation"), app_commands.Choice(name="u-utp", value="u")])
    async def gmrp(self, interaction: discord.Interaction, topic: app_commands.Choice[str]):
        reminders = {
            "missiles": "Arts. 42–45: correct lock/firing calls, visual-range/callsign requirements, five-second hit/defence timing, one active missile, correct countermeasure rules.",
            "guns": "Arts. 44–45: valid guns call, aircraft model visible, five-second salvo/evade procedure.",
            "damage": "Art. 46: 3 HP; two hits disabled; three hits/death triggers the applicable 24-hour consequence; repairs require the prescribed evidence/timing.",
            "evidence": "Art. 51: evidence/validation rules apply to specified and disputed actions. SENTRY distinguishes OBSERVED, ASSESSED and OFFICIALLY_VALIDATED.",
            "automation": "Art. 53: prohibited automation/plugins must not assist actions requiring validation. SENTRY Discord records do not perform combat actions.",
            "u": "Arts. 54–56: U/UTP rules apply. RAF hostile classification is an operational assessment, not automatic engagement authorisation."
        }
        await interaction.response.send_message(reminders[topic.value] + " Consult the current GMRP Code for the controlling text.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(Intelligence(bot))
    from sentry.ai_officer import AIOfficer
    await bot.add_cog(AIOfficer(bot))
