"""Staff Discord commands for retained GeoFS chat intelligence."""
import asyncio

import discord
from discord import app_commands
from discord.ext import commands

from sentry.chat_archive import chat_archive


def _line(row):
    cs = discord.utils.escape_markdown(str(row.get("callsign") or "UNKNOWN")[:48])
    msg = discord.utils.escape_markdown(str(row.get("message") or "")[:220])
    tag = f" [{row.get('force_tag')}]" if row.get("force_tag") else ""
    cat = str(row.get("category") or "GENERAL")
    return f"`#{row.get('id')}` **{cs}**{tag} · {cat} · {msg}"


async def _send_rows(interaction, title, rows):
    lines = [_line(row) for row in rows]
    if not lines:
        return await interaction.response.send_message(f"**{title}**\nNo matching retained messages.", ephemeral=True)
    chunks, current = [], f"**{title}**\n"
    for line in lines:
        if len(current) + len(line) + 1 > 1850:
            chunks.append(current)
            current = ""
        current += line + "\n"
    if current:
        chunks.append(current)
    await interaction.response.send_message(chunks[0], ephemeral=True)
    for chunk in chunks[1:]:
        await interaction.followup.send(chunk, ephemeral=True)


class ChatCommands(commands.Cog):
    chat = app_commands.Group(name="sentry_chat", description="Staff GeoFS chat intelligence")

    def __init__(self, bot):
        self.bot = bot

    @chat.command(name="recent", description="Recent retained GeoFS public chat")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def recent(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 50] = 20):
        rows = await asyncio.to_thread(chat_archive.search, "", "", "", False, False, 0, limit, None)
        await asyncio.to_thread(chat_archive.audit, interaction.user.id, "discord_recent", f"limit={limit}")
        await _send_rows(interaction, "SENTRY CHAT — RECENT", rows)

    @chat.command(name="search", description="Search retained messages or callsigns")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def search(self, interaction: discord.Interaction, query: str, limit: app_commands.Range[int, 1, 50] = 20):
        rows = await asyncio.to_thread(chat_archive.search, query[:240], "", "", False, False, 0, limit, None)
        await asyncio.to_thread(chat_archive.audit, interaction.user.id, "discord_search", query[:240])
        await _send_rows(interaction, f"SENTRY CHAT SEARCH — {discord.utils.escape_markdown(query[:80])}", rows)

    @chat.command(name="callsign", description="Show retained messages matching a callsign")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def callsign(self, interaction: discord.Interaction, callsign: str, limit: app_commands.Range[int, 1, 50] = 20):
        rows = await asyncio.to_thread(chat_archive.search, "", callsign[:96], "", False, False, 0, limit, None)
        await asyncio.to_thread(chat_archive.audit, interaction.user.id, "discord_callsign", callsign[:96])
        await _send_rows(interaction, f"SENTRY CHAT — {discord.utils.escape_markdown(callsign[:80])}", rows)

    @chat.command(name="mrp", description="Recent chat from recognised MRP callsign tags")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def mrp(self, interaction: discord.Interaction, force_tag: str = "", limit: app_commands.Range[int, 1, 50] = 20):
        rows = await asyncio.to_thread(chat_archive.search, "", "", force_tag[:32], True, False, 0, limit, None)
        await asyncio.to_thread(chat_archive.audit, interaction.user.id, "discord_mrp", force_tag[:32])
        await _send_rows(interaction, "SENTRY CHAT — MRP", rows)

    @chat.command(name="ops", description="Combat, command and code-format chat matches")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ops(self, interaction: discord.Interaction, min_score: app_commands.Range[int, 0, 20] = 1, limit: app_commands.Range[int, 1, 50] = 20):
        rows = await asyncio.to_thread(chat_archive.search, "", "", "", False, True, min_score, limit, None)
        await asyncio.to_thread(chat_archive.audit, interaction.user.id, "discord_ops", f"score={min_score}")
        await _send_rows(interaction, "SENTRY CHAT — OPS/CODE", rows)

    @chat.command(name="context", description="Show messages immediately around an archived message")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def context(self, interaction: discord.Interaction, message_id: int):
        rows = await asyncio.to_thread(chat_archive.context, message_id, 8, 8)
        await asyncio.to_thread(chat_archive.audit, interaction.user.id, "discord_context", str(message_id))
        await _send_rows(interaction, f"SENTRY CHAT CONTEXT — #{message_id}", rows)

    @chat.command(name="stats", description="GeoFS chat archive statistics")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def stats(self, interaction: discord.Interaction):
        s = await asyncio.to_thread(chat_archive.stats)
        await interaction.response.send_message(
            f"**SENTRY CHAT** — {s['messages']:,} retained · {s['last_24h']:,} last 24h · "
            f"{s['mrp_messages']:,} MRP · {s['operational_messages']:,} operational · "
            f"{s['retention_days']}d retention · cursor {s['cursor']}",
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(ChatCommands(bot))
