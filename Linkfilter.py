import discord
import re
from datetime import datetime, timedelta, timezone
from redbot.core import commands, Config

class LinkFilter(commands.Cog):
    """Deletes duplicate links using cache-first lookups to avoid rate limits."""

    def __init__(self, bot):
        self.bot = bot
        self.config = Config.get_conf(self, identifier=1234567890, force_registration=True)
        default_guild = {"enabled_channel_id": None, "log_channel_id": None}
        self.config.register_guild(**default_guild)
        self.url_pattern = re.compile(
            r'http[s]?://(?:[a-zA-Z]|[0-9]|[$-_@.&+]|[!*\\(\\),]|(?:%[0-9a-fA-F][0-9a-fA-F]))+'
        )

    @commands.group()
    @commands.admin_or_permissions(manage_guild=True)
    async def linkset(self, ctx):
        """Settings for LinkFilter."""
        pass

    @linkset.command()
    async def channel(self, ctx, channel: discord.TextChannel = None):
        """Set the channel to monitor."""
        cid = channel.id if channel else None
        await self.config.guild(ctx.guild).enabled_channel_id.set(cid)
        await ctx.send(f"Monitoring {channel.mention}." if channel else "Disabled.")

    @linkset.command()
    async def logchannel(self, ctx, channel: discord.TextChannel = None):
        """Set the log channel."""
        cid = channel.id if channel else None
        await self.config.guild(ctx.guild).log_channel_id.set(cid)
        await ctx.send(f"Logging to {channel.mention}." if channel else "Logs disabled.")

    async def _log_deletion(self, guild, author, channel, link, original_url):
        log_id = await self.config.guild(guild).log_channel_id()
        if not log_id: return
        log_chan = guild.get_channel(log_id)
        if not log_chan: return

        embed = discord.Embed(title="Link Deleted (Cached Check)", color=discord.Color.orange(), timestamp=datetime.now(timezone.utc))
        embed.add_field(name="User", value=f"{author} ({author.id})", inline=False)
        embed.add_field(name="Link", value=link, inline=False)
        embed.add_field(name="Original", value=f"[Jump]({original_url})", inline=False)
        await log_chan.send(embed=embed)

    @commands.Cog.listener()
    async def on_message(self, message):
        if message.author.bot or not message.guild:
            return

        enabled_id = await self.config.guild(message.guild).enabled_channel_id()
        if message.channel.id != enabled_id:
            return

        new_links = self.url_pattern.findall(message.content)
        if not new_links:
            return

        now = datetime.now(timezone.utc)
        limit_time = now - timedelta(hours=48)

        # --- STEP 1: CHECK INTERNAL CACHE (Zero Rate Limit Cost) ---
        # We iterate backwards through the bot's internal message cache
        for cached_msg in reversed(self.bot.cached_messages):
            # Ignore messages from other channels or bots
            if cached_msg.channel.id != message.channel.id or cached_msg.author.bot:
                continue
            # Ignore the message that was just sent
            if cached_msg.id == message.id:
                continue
            # Stop if we've reached messages older than 48 hours
            if cached_msg.created_at < limit_time:
                break
            
            old_links = self.url_pattern.findall(cached_msg.content)
            shared = set(new_links) & set(old_links)
            
            if shared:
                await self._process_deletion(message, list(shared)[0], cached_msg.jump_url)
                return

        # --- STEP 2: FALLBACK TO API (Only if necessary) ---
        # If the cache is small or the bot just restarted, we check the API briefly
        # We set a small limit here to prevent heavy rate-limiting
        async for old_msg in message.channel.history(limit=50, before=message, after=limit_time):
            if old_msg.author.bot: continue
            
            old_links = self.url_pattern.findall(old_msg.content)
            shared = set(new_links) & set(old_links)
            if shared:
                await self._process_deletion(message, list(shared)[0], old_msg.jump_url)
                return

    async def _process_deletion(self, message, link, jump_url):
        try:
            await message.delete()
            await self._log_deletion(message.guild, message.author, message.channel, link, jump_url)
            await message.channel.send(f"⚠️ {message.author.mention}, that link was posted recently!", delete_after=5)
        except discord.Forbidden:
            pass
