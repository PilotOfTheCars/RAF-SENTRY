"""Staff-only moderation commands. No member cache, message scans or background loops."""
import datetime as dt
import os
import discord
from discord import app_commands
from discord.ext import commands
from sentry.storage import Store

store = Store(os.getenv("SENTRY_DB_PATH", "./sentry.sqlite3"))


def staff_only(interaction: discord.Interaction) -> bool:
    return interaction.guild is not None and interaction.user.guild_permissions.moderate_members


class Moderation(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def log(self, interaction, action, target, reason):
        store.audit(interaction.guild_id, interaction.user.id, action, target, reason)
        channel_id = os.getenv("SENTRY_MOD_LOG_CHANNEL_ID", "")
        if channel_id.isdecimal():
            channel = self.bot.get_channel(int(channel_id))
            if isinstance(channel, discord.TextChannel) and channel.guild.id == interaction.guild_id:
                try:
                    await channel.send(
                        f"**SENTRY MOD LOG** {discord.utils.escape_markdown(action)} | "
                        f"target \`{target}\` | by <@{interaction.user.id}> | "
                        f"{discord.utils.escape_mentions(discord.utils.escape_markdown(reason[:300]))}",
                        allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    pass

    @app_commands.command(name="sentry_warn", description="Issue a logged staff warning")
    @app_commands.check(staff_only)
    async def warn(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        if not reason.strip():
            return await interaction.response.send_message("A reason is required.", ephemeral=True)
        await self.log(interaction, "WARN", str(member.id), reason)
        await interaction.response.send_message(f"Warning recorded for {member.mention}. Reason: {discord.utils.escape_mentions(reason[:300])}", allowed_mentions=discord.AllowedMentions.none(), ephemeral=True)

    @app_commands.command(name="sentry_timeout", description="Timeout a member for 1–1440 minutes")
    @app_commands.check(staff_only)
    async def timeout(self, interaction: discord.Interaction, member: discord.Member, minutes: app_commands.Range[int, 1, 1440], reason: str):
        if member.id == interaction.user.id or member.id == interaction.guild.owner_id or member.top_role >= interaction.guild.me.top_role:
            return await interaction.response.send_message("Invalid target or insufficient bot role hierarchy.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await member.timeout(dt.timedelta(minutes=minutes), reason=reason[:400])
        await self.log(interaction, "TIMEOUT", str(member.id), reason)
        await interaction.followup.send(f"Timed out {member} for {minutes} minute(s).", ephemeral=True)

    @app_commands.command(name="sentry_kick", description="Kick a member; explicit confirmation required")
    @app_commands.checks.has_permissions(kick_members=True)
    async def kick(self, interaction: discord.Interaction, member: discord.Member, reason: str, confirm: bool = False):
        if not confirm:
            return await interaction.response.send_message("No action taken. Set confirm=true to kick.", ephemeral=True)
        if member.id == interaction.user.id or member.id == interaction.guild.owner_id or member.top_role >= interaction.guild.me.top_role:
            return await interaction.response.send_message("Invalid target or insufficient bot role hierarchy.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await member.kick(reason=reason[:400])
        await self.log(interaction, "KICK", str(member.id), reason)
        await interaction.followup.send(f"Kicked {member}.", ephemeral=True)

    @app_commands.command(name="sentry_ban", description="Ban a member; explicit confirmation required")
    @app_commands.checks.has_permissions(ban_members=True)
    async def ban(self, interaction: discord.Interaction, member: discord.Member, reason: str, confirm: bool = False):
        if not confirm:
            return await interaction.response.send_message("No action taken. Set confirm=true to ban.", ephemeral=True)
        if member.id == interaction.user.id or member.id == interaction.guild.owner_id or member.top_role >= interaction.guild.me.top_role:
            return await interaction.response.send_message("Invalid target or insufficient bot role hierarchy.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        await member.ban(reason=reason[:400], delete_message_seconds=0)
        await self.log(interaction, "BAN", str(member.id), reason)
        await interaction.followup.send(f"Banned {member}.", ephemeral=True)

    @app_commands.command(name="sentry_announce", description="Post a staff announcement; optional @everyone")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def announce(self, interaction: discord.Interaction, message: str, everyone: bool = False, confirm: bool = False):
        if not confirm:
            return await interaction.response.send_message("No announcement sent. Set confirm=true to post.", ephemeral=True)
        if not 1 <= len(message) <= 1700:
            return await interaction.response.send_message("Message must be 1–1700 characters.", ephemeral=True)
        if everyone and not interaction.user.guild_permissions.mention_everyone:
            return await interaction.response.send_message("You lack Mention Everyone permission.", ephemeral=True)
        if not isinstance(interaction.channel, discord.TextChannel):
            return await interaction.response.send_message("Use this in a server text channel.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        # Sanitize embedded mentions; only explicitly requested @everyone is enabled.
        safe = discord.utils.escape_mentions(message)
        prefix = "@everyone\n" if everyone else ""
        await interaction.channel.send(
            "**RAF SENTRY — STAFF ANNOUNCEMENT**\n" + prefix + safe,
            allowed_mentions=discord.AllowedMentions(everyone=everyone, users=False, roles=False))
        await self.log(interaction, "ANNOUNCE", str(interaction.channel.id), message[:300])
        await interaction.followup.send("Announcement sent.", ephemeral=True)

    @app_commands.command(name="sentry_modhistory", description="Show recent moderation audit records")
    @app_commands.check(staff_only)
    async def modhistory(self, interaction: discord.Interaction):
        rows = store.recent_audit(interaction.guild_id, limit=10)
        if not rows:
            return await interaction.response.send_message("No moderation records yet.", ephemeral=True)
        lines = [f"#{r[0]} {r[1]} | target {r[2]} | staff {r[3]} | {discord.utils.escape_mentions(r[4][:70])}" for r in rows]
        await interaction.response.send_message("**SENTRY MOD AUDIT**\n" + "\n".join(lines), ephemeral=True)


async def setup(bot):
    await bot.add_cog(Moderation(bot))
