import os
import asyncio
import logging
import subprocess
import discord
from discord.ext import commands, tasks
from pathlib import Path
from .config import Config
from .database import Database, ClipStatus

logger = logging.getLogger(__name__)


class ReviewSession:
    """Tracks an active review session for a user."""

    def __init__(self, user_id: int, channel_id: int):
        self.user_id = user_id
        self.channel_id = channel_id
        self.current_clip_id: str | None = None
        self.active = True
        self.approved = 0
        self.scrapped = 0


class FailClipperBot(commands.Bot):
    """Discord bot for human-in-the-loop clip review via DMs."""

    def __init__(self, config: Config, database: Database):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.dm_messages = True

        super().__init__(
            command_prefix="!",
            intents=intents,
            help_command=None
        )

        self.config = config
        self.database = database
        self.sessions: dict[int, ReviewSession] = {}  # user_id -> session
        self.owner_id: int | None = config.discord_owner_id or None
        self._last_review_count: int = 0  # Track clips to detect new ones

    async def setup_hook(self):
        """Register commands when bot starts."""
        @self.command(name="review")
        async def review_cmd(ctx: commands.Context):
            await self.review(ctx)

        @self.command(name="status")
        async def status_cmd(ctx: commands.Context):
            await self.status_cmd_handler(ctx)

        @self.command(name="help")
        async def help_cmd(ctx: commands.Context):
            await self.help_cmd_handler(ctx)

    async def on_ready(self):
        logger.info(f"Bot connected as {self.user}")
        logger.info(f"Serving in guilds: {[g.name for g in self.guilds]}")

        # Seed the count so we don't notify for already-existing clips on startup
        clips = self.database.get_clips_by_status(ClipStatus.READY_FOR_REVIEW)
        self._last_review_count = len(clips)
        logger.info(f"Starting with {self._last_review_count} clips ready for review")

        # Start the background watcher
        if not self.check_new_clips.is_running():
            self.check_new_clips.start()

    async def on_message(self, message: discord.Message):
        # Ignore bot's own messages
        if message.author == self.user:
            return

        # Check if user has an active session
        session = self.sessions.get(message.author.id)
        if session and session.active and session.current_clip_id:
            # This message is a response to a review prompt
            await self.handle_review_response(message, session)
            return

        # Process commands
        await self.process_commands(message)

    async def review(self, ctx: commands.Context):
        """Start a review session (works in DMs or servers)."""
        user_id = ctx.author.id

        # Store owner ID for notifications (first user to interact)
        if not self.owner_id:
            self.owner_id = user_id
            logger.info(f"Owner set to user ID: {user_id}")

        # Check if already in session
        if user_id in self.sessions and self.sessions[user_id].active:
            await ctx.send("You already have an active review session. Send `END` to stop it.")
            return

        # If in a server, suggest DMs
        if ctx.guild:
            await ctx.send("Starting review... (Tip: You can also DM me directly!)")

        # Create new session
        session = ReviewSession(user_id, ctx.channel.id)
        self.sessions[user_id] = session

        await ctx.send("**Review session started!**\n"
                      "I'll send clips one at a time. Respond with:\n"
                      "- `Your caption here` - Approve with caption\n"
                      "- `Your caption /addmusic` - Approve with background music\n"
                      "- `SCRAP` - Permanently reject this clip\n"
                      "- `END` - End the review session\n")

        await self.send_next_clip(ctx.channel, session)

    async def send_next_clip(self, channel: discord.TextChannel, session: ReviewSession):
        """Send the next clip for review."""
        clip = self.database.get_next_for_review()

        if not clip:
            await channel.send(
                f"**No more clips to review!**\n"
                f"Session: {session.approved} approved, {session.scrapped} scrapped\n\n"
                f"Running post-processing..."
            )
            session.active = False
            del self.sessions[session.user_id]

            # Auto-trigger postprocess
            if session.approved > 0:
                await self._run_postprocess(channel)
            return

        session.current_clip_id = clip.id

        # Build embed with clip info
        embed = discord.Embed(
            title=clip.title[:256],  # Discord limit
            color=discord.Color.blue()
        )
        embed.add_field(name="Subreddit", value=f"r/{clip.subreddit}", inline=True)
        embed.add_field(name="Upvotes", value=f"{clip.upvotes:,}", inline=True)
        embed.add_field(name="Age", value=f"{clip.post_age_hours}h", inline=True)
        embed.add_field(name="ID", value=clip.id, inline=True)
        embed.set_footer(text="Reply with caption, SCRAP, or END")

        # Send preview video
        preview_path = Path(clip.preview_path) if clip.preview_path else None

        if preview_path and preview_path.exists():
            file = discord.File(str(preview_path), filename=f"{clip.id}.mp4")
            await channel.send(embed=embed, file=file)
        else:
            embed.add_field(name="Error", value="Preview not found", inline=False)
            await channel.send(embed=embed)

    async def handle_review_response(self, message: discord.Message, session: ReviewSession):
        """Handle user's response to a review prompt."""
        content = message.content.strip()
        clip_id = session.current_clip_id

        if not clip_id:
            return

        # Handle END command
        if content.upper() == "END":
            approved = session.approved
            session.active = False
            session.current_clip_id = None
            await message.channel.send(
                f"**Review session ended.**\n"
                f"Session: {approved} approved, {session.scrapped} scrapped"
            )
            del self.sessions[message.author.id]

            # Auto-trigger postprocess
            if approved > 0:
                await message.channel.send("Running post-processing...")
                await self._run_postprocess(message.channel)
            return

        # Handle SCRAP command
        if content.upper() == "SCRAP":
            self.database.mark_scrapped(clip_id)
            session.scrapped += 1
            await message.add_reaction("🗑️")
            await message.channel.send(f"Scrapped `{clip_id}` - added to denylist.")

            # Send next clip
            session.current_clip_id = None
            await self.send_next_clip(message.channel, session)
            return

        # Otherwise, treat as caption (approval)
        caption = content
        music_enabled = False

        # Check for /addmusic modifier
        if "/addmusic" in content.lower():
            music_enabled = True
            caption = content.lower().replace("/addmusic", "").strip()
            # Restore original case for caption
            caption = content[:content.lower().find("/addmusic")].strip()

        if not caption:
            await message.channel.send("Caption cannot be empty. Please provide a caption or send `SCRAP`.")
            return

        # Approve the clip
        self.database.mark_approved(clip_id, caption, music_enabled)
        session.approved += 1

        emoji = "🎵" if music_enabled else "✅"
        await message.add_reaction(emoji)

        music_note = " (with music)" if music_enabled else ""
        await message.channel.send(f"Approved `{clip_id}`{music_note}")

        # Send next clip
        session.current_clip_id = None
        await self.send_next_clip(message.channel, session)

    async def status_cmd_handler(self, ctx: commands.Context):
        """Show current clip statistics."""
        stats = self.database.get_stats()

        embed = discord.Embed(title="Clip Statistics", color=discord.Color.green())
        embed.add_field(name="Total", value=stats.get("total", 0), inline=True)
        embed.add_field(name="Denied", value=stats.get("denied", 0), inline=True)
        embed.add_field(name="\u200b", value="\u200b", inline=True)  # Spacer

        # Status counts
        status_text = ""
        for status_name in ['INGESTED', 'READY_FOR_REVIEW', 'APPROVED', 'SCRAPPED',
                           'READY_TO_UPLOAD', 'UPLOADED', 'FAILED']:
            count = stats.get(status_name, 0)
            if count > 0:
                status_text += f"**{status_name}**: {count}\n"

        if status_text:
            embed.add_field(name="By Status", value=status_text, inline=False)

        await ctx.send(embed=embed)

    async def help_cmd_handler(self, ctx: commands.Context):
        """Show help message."""
        embed = discord.Embed(
            title="Fail Clipper Bot",
            description="Human-in-the-loop clip review for YouTube Shorts",
            color=discord.Color.blue()
        )
        embed.add_field(
            name="Commands",
            value=(
                "`!review` - Start reviewing clips\n"
                "`!status` - Show clip statistics\n"
                "`!help` - Show this message"
            ),
            inline=False
        )
        embed.add_field(
            name="During Review",
            value=(
                "`Your caption here` - Approve with caption\n"
                "`Your caption /addmusic` - Approve + background music\n"
                "`SCRAP` - Permanently reject clip\n"
                "`END` - End review session"
            ),
            inline=False
        )
        await ctx.send(embed=embed)

    @tasks.loop(minutes=2)
    async def check_new_clips(self):
        """Periodically check for new READY_FOR_REVIEW clips and DM the owner."""
        try:
            clips = self.database.get_clips_by_status(ClipStatus.READY_FOR_REVIEW)
            current_count = len(clips)

            # Only notify if new clips appeared and no active review session
            if current_count > self._last_review_count and self.owner_id:
                new_count = current_count - self._last_review_count
                self._last_review_count = current_count

                # Don't notify if owner is already in a review session
                if self.owner_id in self.sessions:
                    return

                user = await self.fetch_user(self.owner_id)
                if user:
                    await user.send(
                        f"**{new_count} new clip{'s' if new_count != 1 else ''} ready for review!** "
                        f"({current_count} total waiting)\n\n"
                        f"Send `!review` to start captioning."
                    )
                    logger.info(f"Notified owner: {new_count} new clips ready")

            self._last_review_count = current_count

        except Exception as e:
            logger.error(f"Error checking for new clips: {e}")

    @check_new_clips.before_loop
    async def before_check_new_clips(self):
        await self.wait_until_ready()

    async def _run_postprocess(self, channel):
        """Run post-processing in a background thread."""
        try:
            from .postprocess import PostProcessor
            processor = PostProcessor(self.config, self.database)

            # Run in executor to avoid blocking the bot
            loop = asyncio.get_event_loop()
            stats = await loop.run_in_executor(None, processor.postprocess_all_approved)

            if stats["processed"] > 0:
                await channel.send(
                    f"**Post-processing complete!**\n"
                    f"{stats['processed']} clips finalized, {stats['failed']} failed.\n"
                    f"Clips are now `READY_TO_UPLOAD`."
                )
            else:
                await channel.send("No clips to post-process.")

        except Exception as e:
            logger.error(f"Post-processing failed: {e}")
            await channel.send(f"Post-processing error: {e}")

    async def notify_upload_success(self, clip_id: str, youtube_url: str):
        """Send DM notification when upload succeeds."""
        if not self.owner_id:
            logger.warning("No owner ID set, can't send notification")
            return

        try:
            user = await self.fetch_user(self.owner_id)
            if user:
                clip = self.database.get_clip(clip_id)
                title = clip.title[:100] if clip else clip_id
                await user.send(f"✅ **Uploaded:** {title}\n{youtube_url}")
        except Exception as e:
            logger.error(f"Failed to send upload notification: {e}")

    async def notify_upload_failure(self, clip_id: str, error: str):
        """Send DM notification when upload fails."""
        if not self.owner_id:
            logger.warning("No owner ID set, can't send notification")
            return

        try:
            user = await self.fetch_user(self.owner_id)
            if user:
                await user.send(f"❌ **Upload failed:** `{clip_id}`\n```{error[:500]}```")
        except Exception as e:
            logger.error(f"Failed to send failure notification: {e}")


def run_bot(config: Config):
    """Run the Discord bot."""
    if not config.discord_bot_token:
        logger.error("DISCORD_BOT_TOKEN not set in environment")
        return

    database = Database(config.database_path)
    bot = FailClipperBot(config, database)

    logger.info("Starting Discord bot...")
    bot.run(config.discord_bot_token)
