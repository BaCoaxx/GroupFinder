"""
BoardCog — manages the single persistent Group Finder board message.

Responsibilities:
- Create the board message on first run.
- Save its message ID in the database.
- Edit it whenever groups change.
- Recover the existing message on restart; recreate if deleted.
- Coalesce rapid successive update requests into a single API call.
- Periodic safety refresh every 5 minutes.
"""

import asyncio
import logging
from pathlib import Path

import discord
from discord.ext import commands, tasks

from ..database import Database
from ..config import Config
from ..ui.embeds import build_board_embeds
from ..ui.views import BoardView

logger = logging.getLogger(__name__)

BOARD_MSG_KEY  = "board_message_id"
BOARD_ICON_KEY = "board_icon_url"
REFRESH_INTERVAL = 300  # seconds between periodic safety refreshes

ICON_PATH = Path(__file__).parent.parent / "assets" / "icon.jpg"


class BoardCog(commands.Cog, name="BoardCog"):
    def __init__(self, bot: commands.Bot, db: Database, config: Config):
        self.bot = bot
        self.db = db
        self.config = config
        self._dirty = False
        self._update_task: asyncio.Task | None = None
        self.periodic_refresh.start()

    def cog_unload(self):
        self.periodic_refresh.cancel()

    # ── Public API ───────────────────────────────────────────────────────────

    async def schedule_board_update(self):
        """
        Request a board update. Multiple calls within 2 seconds are coalesced
        into a single edit to avoid Discord rate limits.
        """
        self._dirty = True
        if self._update_task is None or self._update_task.done():
            self._update_task = asyncio.create_task(self._deferred_update())

    async def update_board(self):
        """Force an immediate board update."""
        self._dirty = False
        await self._do_update()

    # ── Internal ─────────────────────────────────────────────────────────────

    async def _deferred_update(self):
        await asyncio.sleep(2)
        if self._dirty:
            self._dirty = False
            await self._do_update()

    async def _do_update(self):
        channel = self.bot.get_channel(self.config.group_finder_channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(self.config.group_finder_channel_id)
            except discord.NotFound:
                logger.error("Group Finder channel %d not found.", self.config.group_finder_channel_id)
                return
            except discord.Forbidden:
                logger.error("No permission to access Group Finder channel.")
                return

        groups = await self.db.get_active_groups()
        icon_url = await self.db.get_config(BOARD_ICON_KEY)
        embeds = build_board_embeds(groups, design=self.config.board_design, icon_url=icon_url)
        view = BoardView()

        message_id_str = await self.db.get_config(BOARD_MSG_KEY)
        if message_id_str:
            try:
                message = await channel.fetch_message(int(message_id_str))
                # Don't pass attachments — Discord preserves the existing icon attachment
                await message.edit(embeds=embeds, view=view)
                logger.debug("Board message updated (id=%s).", message_id_str)
                return
            except discord.NotFound:
                logger.info("Board message was deleted. Creating a new one.")
            except discord.Forbidden:
                logger.error("No permission to edit board message.")
                return
            except discord.HTTPException as exc:
                logger.warning("Failed to edit board message: %s", exc)

        # Create a new board message, uploading the icon if available
        try:
            if ICON_PATH.exists():
                # Use attachment:// reference on initial send so Discord hosts it
                embeds_with_attach = build_board_embeds(
                    groups,
                    design=self.config.board_design,
                    icon_url="attachment://gf_icon.jpg",
                )
                message = await channel.send(
                    embeds=embeds_with_attach,
                    view=view,
                    file=discord.File(str(ICON_PATH), filename="gf_icon.jpg"),
                )
                # Cache the permanent CDN URL so future edits don't re-upload
                if message.attachments:
                    await self.db.set_config(BOARD_ICON_KEY, message.attachments[0].url)
            else:
                message = await channel.send(embeds=embeds, view=view)

            await self.db.set_config(BOARD_MSG_KEY, str(message.id))
            logger.info("New board message created (id=%d).", message.id)
        except discord.Forbidden:
            logger.error("No permission to send messages in Group Finder channel.")
        except discord.HTTPException as exc:
            logger.error("Failed to send board message: %s", exc)

    # ── Periodic safety refresh ───────────────────────────────────────────────

    @tasks.loop(seconds=REFRESH_INTERVAL)
    async def periodic_refresh(self):
        try:
            await self._do_update()
        except Exception:
            logger.exception("Error during periodic board refresh")

    @periodic_refresh.before_loop
    async def before_periodic_refresh(self):
        await self.bot.wait_until_ready()
        # Initial board setup on startup
        await asyncio.sleep(2)
        try:
            # Re-register the persistent view so buttons work after restart
            self.bot.add_view(BoardView())
            await self._do_update()
        except Exception:
            logger.exception("Error during initial board setup")
