"""Small in-memory automod. Enabled only when message/member intents are explicitly enabled."""
import collections
import os
import re
import time
import discord
from discord.ext import commands

URL_RE = re.compile(r"https?://|discord(?:app)?\.com/invite|discord\.gg/", re.I)


class AutoMod(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.enabled = os.getenv("SENTRY_AUTOMOD", "false").lower() == "true"
        self.spam = collections.defaultdict(collections.deque)
        self.joins = collections.defaultdict(collections.deque)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not self.enabled or not message.guild or message.author.bot or not message.content:
            return
        if message.author.guild_permissions.manage_messages:
            return
        now = time.monotonic()
        key = (message.guild.id, message.author.id)
        q = self.spam[key]
        q.append(now)
        while q and now - q[0] > 8: q.popleft()
        reason = None
        if len(q) >= 7: reason = "rapid spam"
        elif len(message.mentions) >= 8: reason = "mass mention"
        elif len(message.content) >= 20 and sum(c.isupper() for c in message.content) / max(1, sum(c.isalpha() for c in message.content)) > .85: reason = "excessive caps"
        # Link blocking is deliberately opt-in; legitimate links are otherwise untouched.
        elif os.getenv("SENTRY_BLOCK_LINKS", "false").lower() == "true" and URL_RE.search(message.content): reason = "link blocked by server policy"
        if reason:
            try:
                await message.delete()
                await message.channel.send(f"SENTRY AUTOMOD: message removed ({reason}).", delete_after=8, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        if not self.enabled: return
        now = time.monotonic(); q = self.joins[member.guild.id]; q.append(now)
        while q and now - q[0] > 20: q.popleft()
        if len(q) >= int(os.getenv("SENTRY_RAID_THRESHOLD", "8")):
            cid = os.getenv("SENTRY_ALERT_CHANNEL_ID", "")
            if cid.isdecimal():
                channel = member.guild.get_channel(int(cid))
                if channel:
                    try: await channel.send("**SENTRY RAID WARNING** — unusual join rate detected. Automatic mass punishment is disabled; staff review required.")
                    except discord.HTTPException: pass

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        # Intentionally no deleted-message cache: saves RAM and avoids retaining message content.
        return


async def setup(bot):
    await bot.add_cog(AutoMod(bot))
