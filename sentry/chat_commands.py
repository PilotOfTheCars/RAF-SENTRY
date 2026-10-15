"""Staff Discord views for MRP and operational GeoFS chat."""
import discord
from discord import app_commands
from discord.ext import commands
from sentry.chat_archive import chat_archive


def render(rows):
    out=[]
    for row in rows[:20]:
        tag=f" [{row['force_tag']}]" if row.get('force_tag') else ''
        cs=discord.utils.escape_markdown(str(row.get('callsign') or 'UNKNOWN')[:40])
        msg=discord.utils.escape_markdown(str(row.get('message') or '')[:220])
        out.append(f"**{cs}**{tag} — {msg}")
    return "\n".join(out) or "No matching retained messages."


class ChatCommands(commands.Cog):
    @app_commands.command(name="sentry_chat_mrp", description="Staff: recent MRP-tagged GeoFS chat")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def mrp(self, interaction: discord.Interaction):
        await interaction.response.send_message(render(chat_archive.search(mrp_only=True, limit=20)), ephemeral=True)

    @app_commands.command(name="sentry_chat_ops", description="Staff: recent operational/code GeoFS chat")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ops(self, interaction: discord.Interaction):
        await interaction.response.send_message(render(chat_archive.search(ops_only=True, limit=20)), ephemeral=True)

    @app_commands.command(name="sentry_chat_stats", description="Staff: GeoFS chat archive statistics")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def stats(self, interaction: discord.Interaction):
        s=chat_archive.stats()
        await interaction.response.send_message(
            f"**SENTRY CHAT** — {s['messages']:,} retained · {s['last_24h']:,} last 24h · {s['mrp_messages']:,} MRP · {s['operational_messages']:,} operational · {s['retention_days']}d retention",
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(ChatCommands(bot))
