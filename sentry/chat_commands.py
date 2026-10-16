"""Staff-only Discord commands for RAF SENTRY bot-simulation chat intelligence."""
import asyncio
import os

import discord
from discord import app_commands
from discord.ext import commands

from sentry.chat_store import chat_archive
from sentry.chat_query import bot_profile, recent_gaps, search_mrp, storage_diagnostics

PUBLIC_URL = os.getenv("SENTRY_PUBLIC_URL", "https://raf-sentry.onrender.com").rstrip("/")


def _clip(value, n):
    return discord.utils.escape_markdown(str(value or "")[:n])


def _render(rows, title):
    if not rows:
        return title + "\nNo matching archived bot messages."
    lines = [title]
    for row in rows[:18]:
        tag = f" [{_clip(row.get('mrp_tag'), 20)}]" if row.get("mrp_tag") else ""
        ident = row.get("bot_account_id") or row.get("bot_uid") or "?"
        lines.append(
            f"`#{row.get('id')}` **{_clip(row.get('callsign'), 36)}**{tag} "
            f"`{_clip(row.get('category'), 12)}` `{_clip(ident, 18)}` — {_clip(row.get('message'), 170)}"
        )
    return "\n".join(lines)[:1950]


def _bytes(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024


class ChatCommands(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def _search(self, **kwargs):
        return await asyncio.to_thread(chat_archive.search, **kwargs)

    @app_commands.command(name="sentry_chat_search", description="Staff: search the bot-simulation chat archive")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def search(self, interaction: discord.Interaction, query: str, limit: app_commands.Range[int, 1, 50] = 20):
        await interaction.response.defer(ephemeral=True)
        rows = await self._search(query=query, limit=limit)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "search", query)
        await interaction.followup.send(_render(rows, f"**SENTRY CHAT SEARCH — {discord.utils.escape_markdown(query[:80])}**"), ephemeral=True)

    @app_commands.command(name="sentry_chat_user", description="Staff: complete archived history for a simulation bot ID")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def user(self, interaction: discord.Interaction, bot_id: str, limit: app_commands.Range[int, 1, 50] = 25):
        await interaction.response.defer(ephemeral=True)
        rows = await self._search(bot_id=bot_id, limit=limit)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "bot_history", bot_id)
        await interaction.followup.send(_render(rows, f"**SENTRY BOT HISTORY — `{discord.utils.escape_markdown(bot_id[:80])}`**"), ephemeral=True)

    @app_commands.command(name="sentry_chat_profile", description="Staff: aggregate a simulation bot's archived chat history")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def profile(self, interaction: discord.Interaction, bot_id: str):
        await interaction.response.defer(ephemeral=True)
        p = await asyncio.to_thread(bot_profile, bot_id)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "bot_profile", bot_id)
        callsigns = ", ".join(f"{_clip(name,28)} ({count})" for name, count in p["callsigns"][:6]) or "none"
        tags = ", ".join(f"{_clip(name,12)} ({count})" for name, count in p["tags"][:6]) or "none"
        cats = ", ".join(f"{_clip(name,16)} ({count})" for name, count in p["categories"][:6]) or "none"
        await interaction.followup.send(
            f"**SENTRY BOT CHAT PROFILE — `{discord.utils.escape_markdown(bot_id[:80])}`**\n"
            f"Messages scanned: **{p['messages_scanned']:,}**{'+' if p['truncated'] else ''}\n"
            f"First archived: `{p['first_seen'] or 'none'}`\nLast archived: `{p['last_seen'] or 'none'}`\n"
            f"Callsigns: {callsigns}\nMRP tags: {tags}\nCategories: {cats}",
            ephemeral=True,
        )

    @app_commands.command(name="sentry_chat_callsign", description="Staff: archived messages matching a callsign")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def callsign(self, interaction: discord.Interaction, callsign: str, limit: app_commands.Range[int, 1, 50] = 25):
        await interaction.response.defer(ephemeral=True)
        rows = await self._search(callsign=callsign, limit=limit)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "callsign", callsign)
        await interaction.followup.send(_render(rows, f"**SENTRY CALLSIGN CHAT — {discord.utils.escape_markdown(callsign[:64])}**"), ephemeral=True)

    @app_commands.command(name="sentry_chat_mrp", description="Staff: archived MRP-tagged simulation chat")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def mrp(self, interaction: discord.Interaction, force_tag: str = "", limit: app_commands.Range[int, 1, 50] = 25):
        await interaction.response.defer(ephemeral=True)
        rows = await asyncio.to_thread(search_mrp, force_tag, limit, None)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "mrp", force_tag)
        label = force_tag.upper().strip("[]") if force_tag else "ALL TAGS"
        await interaction.followup.send(_render(rows, f"**SENTRY MRP CHAT — {discord.utils.escape_markdown(label[:32])}**"), ephemeral=True)

    @app_commands.command(name="sentry_chat_ops", description="Staff: likely combat/operational/code-format bot messages")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ops(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 50] = 25):
        await interaction.response.defer(ephemeral=True)
        rows = await self._search(operational=True, limit=limit)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "operational")
        await interaction.followup.send(_render(rows, "**SENTRY OPERATIONAL/CODE CHAT**"), ephemeral=True)

    @app_commands.command(name="sentry_chat_combat", description="Staff: likely dogfight/combat simulation messages")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def combat(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 50] = 25):
        await interaction.response.defer(ephemeral=True)
        rows = await self._search(category="COMBAT", limit=limit)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "combat")
        await interaction.followup.send(_render(rows, "**SENTRY COMBAT CHAT**"), ephemeral=True)

    @app_commands.command(name="sentry_chat_context", description="Staff: show messages surrounding an archived message")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def context(self, interaction: discord.Interaction, message_id: int, radius: app_commands.Range[int, 1, 12] = 5):
        await interaction.response.defer(ephemeral=True)
        rows = await asyncio.to_thread(chat_archive.context, message_id, radius)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "context", str(message_id))
        await interaction.followup.send(_render(rows, f"**SENTRY CHAT CONTEXT — #{message_id}**"), ephemeral=True)

    @app_commands.command(name="sentry_chat_gaps", description="Staff: show detected gaps in the GeoFS bot-chat feed")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def gaps(self, interaction: discord.Interaction, limit: app_commands.Range[int, 1, 30] = 10):
        await interaction.response.defer(ephemeral=True)
        rows = await asyncio.to_thread(recent_gaps, limit)
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "collection_gaps")
        if not rows:
            text = "**SENTRY CHAT COLLECTION GAPS**\nNo detected message-ID gaps."
        else:
            lines = ["**SENTRY CHAT COLLECTION GAPS**"]
            for row in rows:
                missing = int(row["missing_to"]) - int(row["missing_from"]) + 1
                lines.append(f"`{row['missing_from']}–{row['missing_to']}` · {missing:,} message ID(s) · {row['detected_at']}")
            text = "\n".join(lines)[:1950]
        await interaction.followup.send(text, ephemeral=True)

    @app_commands.command(name="sentry_chat_web", description="Staff: open the SENTRY Chat Intelligence console")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def web_console(self, interaction: discord.Interaction):
        await asyncio.to_thread(chat_archive.audit, f"discord:{interaction.user.id}", "web_link")
        await interaction.response.send_message(
            f"**SENTRY CHAT INTELLIGENCE**\n{PUBLIC_URL}/radar/chat\nThe web console requires the separate RAF staff web login.",
            ephemeral=True,
        )

    @app_commands.command(name="sentry_chat_stats", description="Staff: bot-simulation chat archive status")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def stats(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        s, storage = await asyncio.gather(
            asyncio.to_thread(chat_archive.stats),
            asyncio.to_thread(storage_diagnostics),
        )
        await interaction.followup.send(
            "**SENTRY CHAT INTELLIGENCE**\n"
            f"Enabled: **{s.get('enabled')}** · bot-only mode: **{s.get('bot_only_mode')}** · storage: **{s.get('storage')}**\n"
            f"Messages: **{s.get('messages', 0):,}** · last 24h: **{s.get('last_24h', 0):,}** · MRP: **{s.get('mrp_messages', 0):,}**\n"
            f"Operational: **{s.get('operational_messages', 0):,}** · combat: **{s.get('combat_messages', 0):,}** · detected collection gaps: **{s.get('collection_gaps', 0):,}**\n"
            f"DB size: **{_bytes(storage.get('database_bytes'))}** · chat table: **{_bytes(storage.get('chat_table_bytes'))}**\n"
            f"Last source message ID: `{s.get('last_source_msg_id')}` · error: `{s.get('last_error') or 'none'}`",
            ephemeral=True,
        )


async def setup(bot):
    await bot.add_cog(ChatCommands(bot))
