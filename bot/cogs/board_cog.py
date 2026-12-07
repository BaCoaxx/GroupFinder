"""
BoardCog — manages persistent Group Finder board messages.

The board is a plain embed with no interactive components.
Buttons live separately in the ephemeral /groupfinder hub.

Supports multiple channels:
  - The main configured channel always has a board (posted on startup).
  - /showlist posts an additional board in any channel and tracks it.
  - Every board across all channels is updated simultaneously on any change.
"""

import asyncio
import logging
from pathlib import Path
from typing import List, Optional, Tuple

import discord
from discord.ext import commands, tasks

from ..database import Database
from ..config import Config
from ..ui.embeds import build_board_embeds

logger = logging.getLogger(__name__)

AVATAR_KEY = "avatar_applied"
REFRESH_INTERVAL = 300  # seconds between periodic safety refreshes

ICON_PATH = Path(__file__).parent.parent / "assets" / "icon.png"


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
        Request a board update. Calls within 2 seconds are coalesced into one
        edit to avoid Discord rate limits.
        """
        self._dirty = True
        if self._update_task is None or self._update_task.done():
            self._update_task = asyncio.create_task(self._deferred_update())

    async def update_board(self):
        """Force an immediate update of all registered boards."""
        self._dirty = False
        await self._do_update()

    def _icon_url(self) -> Optional[str]:
        user = self.bot.user
        if user is None:
            return None
        return user.display_avatar.url

    async def _ensure_avatar(self):
        """Apply the emblem as the bot avatar once, then reuse that URL."""
        if await self.db.get_config(AVATAR_KEY) == "1":
            return
        if not ICON_PATH.exists() or self.bot.user is None:
            return
        try:
            await self.bot.user.edit(avatar=ICON_PATH.read_bytes())
            await self.db.set_config(AVATAR_KEY, "1")
            logger.info("Bot avatar set from %s.", ICON_PATH.name)
        except discord.HTTPException:
            logger.exception("Could not set the bot avatar")

    async def post_board_to_channel(
        self,
        channel: discord.TextChannel,
        groups=None,
        icon_url: Optional[str] = None,
    ) -> bool:
        """
        Post (or refresh) the board in the given channel.
        Returns True on success.  Called by /showlist and on startup.
        """
        if groups is None:
            groups = await self.db.get_active_groups()
        if icon_url is None:
            icon_url = self._icon_url()

        embeds = build_board_embeds(groups, icon_url=icon_url)

        try:
            message = await channel.send(embeds=embeds)
            await self.db.set_board_message(channel.id, message.id)
            logger.info("Board posted in channel %d (message id=%d).", channel.id, message.id)
            return True
        except discord.Forbidden:
            logger.error("No permission to send in channel %d.", channel.id)
            return False
        except discord.HTTPException as exc:
            logger.error("Failed to send board in channel %d: %s", channel.id, exc)
            return False

    # ── Internal ─────────────────────────────────────────────────────────────

    async def _deferred_update(self):
        await asyncio.sleep(2)
        if self._dirty:
            self._dirty = False
            await self._do_update()

    async def _do_update(self):
        icon_url = self._icon_url()
        groups   = await self.db.get_active_groups()
        boards   = await self.db.get_all_board_messages()

        if not boards:
            # No boards registered yet — post to the main configured channel
            main_ch = self.bot.get_channel(self.config.group_finder_channel_id)
            if main_ch:
                await self.post_board_to_channel(main_ch, groups, icon_url)
            return

        for channel_id, message_id in boards:
            await self._update_one(channel_id, message_id, groups, icon_url)

    async def _update_one(
        self,
        channel_id: int,
        message_id: int,
        groups: list,
        icon_url: Optional[str],
    ):
        channel = self.bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(channel_id)
            except discord.NotFound:
                logger.warning("Board channel %d not found — removing.", channel_id)
                await self.db.remove_board_message(channel_id)
                return
            except discord.Forbidden:
                logger.warning("No access to board channel %d — removing.", channel_id)
                await self.db.remove_board_message(channel_id)
                return

        embeds = build_board_embeds(groups, icon_url=icon_url)

        try:
            message = await channel.fetch_message(message_id)
            await message.edit(embeds=embeds, attachments=[])
            logger.debug("Board updated in channel %d.", channel_id)
            return
        except discord.NotFound:
            logger.info("Board message deleted in channel %d — recreating.", channel_id)
        except discord.Forbidden:
            logger.error("Cannot edit board in channel %d.", channel_id)
            return
        except discord.HTTPException as exc:
            logger.warning("Edit failed in channel %d: %s", channel_id, exc)
            return

        # Recreate the message in this channel
        await self.post_board_to_channel(channel, groups, icon_url)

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
        await asyncio.sleep(2)
        try:
            await self._ensure_avatar()
            # Migrate legacy board_message_id key (from pre-multi-channel era)
            old_msg_id = await self.db.get_config("board_message_id")
            if old_msg_id:
                boards = await self.db.get_all_board_messages()
                main_id = self.config.group_finder_channel_id
                if not any(ch == main_id for ch, _ in boards):
                    await self.db.set_board_message(main_id, int(old_msg_id))
                    logger.info("Migrated legacy board_message_id to board_messages table.")

            # Ensure the main channel has a board
            boards = await self.db.get_all_board_messages()
            main_id = self.config.group_finder_channel_id
            if not any(ch == main_id for ch, _ in boards):
                main_ch = self.bot.get_channel(main_id)
                if main_ch:
                    await self.post_board_to_channel(main_ch)
                    return

            await self._do_update()
        except Exception:
            logger.exception("Error during initial board setup")
