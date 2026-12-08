"""
BoardCog — manages persistent Group Finder board messages.

Each board is one message, edited in place. It lists every category, three
events per page, earliest start time first. Previous and Next update that
same message. The category filter lives only on the private /groupfinder
dashboard.

Supports multiple channels:
  - The main configured channel always has a board (posted on startup).
  - /showlist posts an additional board in any channel and tracks it.
  - Every board across all channels is updated simultaneously on any change.
"""

import asyncio
import logging
from pathlib import Path
from typing import Optional

import discord
from discord.ext import commands, tasks

from ..database import Database
from ..config import Config
from ..ui.embeds import build_board_embeds
from ..ui.views import PublicBoardView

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
        self._pages: dict[int, int] = {}
        self._lock = asyncio.Lock()
        self.periodic_refresh.start()

    async def cog_load(self):
        # Keeps Previous / Next working after a restart. Message edits register
        # their own copy of the view for the current page.
        self.bot.add_view(PublicBoardView(listener=True))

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

        rendered = build_board_embeds(groups, icon_url=icon_url, page=0)
        view = PublicBoardView(page=rendered.page, total_pages=rendered.total_pages)

        try:
            message = await channel.send(embeds=rendered.embeds, view=view)
            self._pages[message.id] = rendered.page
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

        recreate = False
        async with self._lock:
            page = self._pages.get(message_id, 0)
            rendered = build_board_embeds(groups, icon_url=icon_url, page=page)
            self._pages[message_id] = rendered.page
            view = PublicBoardView(page=rendered.page, total_pages=rendered.total_pages)

            try:
                message = await channel.fetch_message(message_id)
                await message.edit(embeds=rendered.embeds, view=view, attachments=[])
                logger.debug("Board updated in channel %d (page %d).", channel_id, rendered.page + 1)
                return
            except discord.NotFound:
                logger.info("Board message deleted in channel %d — recreating.", channel_id)
                self._pages.pop(message_id, None)
                recreate = True
            except discord.Forbidden:
                logger.error("Cannot edit board in channel %d.", channel_id)
                return
            except discord.HTTPException as exc:
                logger.warning("Edit failed in channel %d: %s", channel_id, exc)
                return

        if recreate:
            await self.post_board_to_channel(channel, groups, icon_url)

    async def turn_page(self, interaction: discord.Interaction, delta: int):
        """Move one public board message to the previous or next page."""
        message = interaction.message
        if message is None:
            try:
                if not interaction.response.is_done():
                    await interaction.response.send_message(
                        "This board message is no longer available.",
                        ephemeral=True,
                    )
            except discord.HTTPException as exc:
                logger.warning("Could not report a missing board message: %s", exc)
            return

        try:
            if not interaction.response.is_done():
                await interaction.response.defer()
        except discord.InteractionResponded:
            pass
        except discord.HTTPException as exc:
            logger.warning("Could not acknowledge board page turn: %s", exc)
            return

        try:
            async with self._lock:
                groups = await self.db.get_active_groups()
                current = self._pages.get(message.id, 0)
                rendered = build_board_embeds(
                    groups,
                    icon_url=self._icon_url(),
                    page=current + delta,
                )
                self._pages[message.id] = rendered.page
                view = PublicBoardView(page=rendered.page, total_pages=rendered.total_pages)
                await interaction.edit_original_response(embeds=rendered.embeds, view=view)
        except discord.NotFound:
            logger.info("Board message %s disappeared during a page turn.", message.id)
            self._pages.pop(message.id, None)
        except discord.HTTPException as exc:
            logger.warning("Board page update failed: %s", exc)
        except Exception:
            logger.exception("Unexpected error while turning the board page")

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
