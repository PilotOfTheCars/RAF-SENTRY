"""GeoFS chat ingestion hook for the existing headless /update collector."""
import os

from discord.ext import commands, tasks

from sentry.chat_archive import chat_archive
from sentry.headless_probe import headless_probe

CHAT_ENABLED = os.getenv("SENTRY_CHAT_ENABLED", "true").lower() == "true"


def install_hook():
    if getattr(headless_probe, "_chat_archive_hooked", False):
        return
    original = headless_probe._consume

    def consume_with_chat(data, source):
        original(data, source)
        if not CHAT_ENABLED or source != "update" or not isinstance(data, dict):
            return
        messages = data.get("chatMessages")
        if not isinstance(messages, list) or not messages:
            return
        try:
            last_id = int(data.get("lastMsgId"))
        except (TypeError, ValueError):
            last_id = None
        first_id = (last_id - len(messages) + 1) if last_id is not None else None
        for index, item in enumerate(messages):
            if not isinstance(item, dict):
                continue
            source_id = first_id + index if first_id is not None else None
            chat_archive.ingest(
                source_id,
                str(item.get("cs") or "UNKNOWN"),
                item.get("msg") or "",
            )

    headless_probe._consume = consume_with_chat
    headless_probe._chat_archive_hooked = True


class ChatIngest(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        install_hook()
        self.chat_feed_retry.start()

    def cog_unload(self):
        self.chat_feed_retry.cancel()

    @tasks.loop(seconds=30)
    async def chat_feed_retry(self):
        # /map does not carry chat. If the detached /update identity was not
        # assigned, allow a low-rate retry instead of permanently losing chat.
        if CHAT_ENABLED and headless_probe.credentials_configured and headless_probe.local_update_suspended:
            headless_probe.local_update_suspended = False
            headless_probe._rejected_update_count = 0

    @chat_feed_retry.before_loop
    async def before_retry(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    install_hook()
    await bot.add_cog(ChatIngest(bot))
