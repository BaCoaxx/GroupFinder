"""
TaskCog — background asyncio tasks:

1. reminder_loop   (every 60 s)  – send DM reminders before events start.
2. lifecycle_loop  (every 5 min) – transition group statuses at event time.
3. purge_loop      (every 24 h)  – delete old inactive groups from the DB.

All logic recovers naturally from bot restarts because it queries the DB on
every iteration rather than keeping in-memory state.
"""

import asyncio
import logging
from datetime import datetime, timezone, timedelta

import discord
from discord.ext import commands, tasks

from ..database import Database
from ..config import Config
from ..models import GroupStatus
from ..ui.embeds import reminder_embed, cancellation_embed

logger = logging.getLogger(__name__)


class TaskCog(commands.Cog, name="TaskCog"):
    def __init__(self, bot: commands.Bot, db: Database, config: Config):
        self.bot = bot
        self.db = db
        self.config = config
        self.reminder_loop.start()
        self.lifecycle_loop.start()
        self.purge_loop.start()

    def cog_unload(self):
        self.reminder_loop.cancel()
        self.lifecycle_loop.cancel()
        self.purge_loop.cancel()

    # ── Reminders ────────────────────────────────────────────────────────────

    @tasks.loop(seconds=60)
    async def reminder_loop(self):
        try:
            await self._send_reminders()
        except Exception:
            logger.exception("Error in reminder_loop")

    @reminder_loop.before_loop
    async def before_reminders(self):
        await self.bot.wait_until_ready()

    async def _send_reminders(self):
        cutoff = datetime.now(timezone.utc) + timedelta(minutes=self.config.reminder_minutes)
        rows = await self.db.get_pending_reminder_rows(cutoff)

        if not rows:
            return

        # Group rows by group_id to fetch each group once
        from collections import defaultdict
        by_group: dict[int, list] = defaultdict(list)
        for row in rows:
            by_group[row[0]].append(row)

        for group_id, members in by_group.items():
            group = await self.db.get_group(group_id)
            if not group or group.status not in {
                GroupStatus.OPEN, GroupStatus.FULL, GroupStatus.READY
            }:
                # Mark all as sent so we don't retry for a stale group
                for row in members:
                    await self.db.mark_reminder_sent(row[5])  # member_id
                continue

            embed = reminder_embed(group, self.config.board_design)

            for row in members:
                member_id = row[5]
                user_id = row[6]
                try:
                    user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
                    await user.send(embed=embed)
                    logger.info(
                        "Reminder sent to user %d for group %d (%s)",
                        user_id, group_id, group.title,
                    )
                except discord.Forbidden:
                    logger.warning("Cannot DM user %d (DMs closed).", user_id)
                except discord.NotFound:
                    logger.warning("User %d not found.", user_id)
                except Exception:
                    logger.exception("Failed to send reminder to user %d", user_id)
                finally:
                    await self.db.mark_reminder_sent(member_id)

    # ── Lifecycle transitions ─────────────────────────────────────────────────

    @tasks.loop(seconds=300)
    async def lifecycle_loop(self):
        try:
            await self._process_lifecycle()
        except Exception:
            logger.exception("Error in lifecycle_loop")

    @lifecycle_loop.before_loop
    async def before_lifecycle(self):
        await self.bot.wait_until_ready()

    async def _process_lifecycle(self):
        board_updated = False

        # ── Groups whose event time has passed ──────────────────────────────
        expired_groups = await self.db.get_groups_past_event_time()
        for group in expired_groups:
            if group.has_minimum:
                new_status = GroupStatus.STARTED
                reason = None
                logger.info(
                    "Group %d '%s' reached minimum attendance — marking STARTED.",
                    group.id, group.title,
                )
            else:
                new_status = GroupStatus.CANCELLED
                reason = (
                    f"Minimum attendance of {group.minimum_players} player(s) was not reached "
                    f"(only {group.member_count} signed up)."
                )
                logger.info(
                    "Group %d '%s' did not reach minimum — auto-cancelled.",
                    group.id, group.title,
                )

            await self.db.set_group_status(group.id, new_status, reason)
            board_updated = True

            if new_status == GroupStatus.CANCELLED:
                await self._notify_cancellation(group, reason)

        # ── STARTED groups past auto-complete window ─────────────────────────
        completed = await self.db.get_started_groups_past_completion(
            self.config.auto_complete_hours
        )
        for group in completed:
            await self.db.set_group_status(group.id, GroupStatus.COMPLETED)
            logger.info("Group %d '%s' auto-marked COMPLETED.", group.id, group.title)
            board_updated = True

        if board_updated:
            board_cog = self.bot.cogs.get("BoardCog")
            if board_cog:
                await board_cog.schedule_board_update()

    async def _notify_cancellation(self, group, reason: str):
        embed = cancellation_embed(group, reason, self.config.board_design)
        member_ids = await self.db.get_member_discord_ids(group.id)
        for uid in member_ids:
            try:
                user = self.bot.get_user(uid) or await self.bot.fetch_user(uid)
                await user.send(embed=embed)
            except discord.Forbidden:
                pass
            except discord.NotFound:
                pass
            except Exception:
                logger.exception("Failed to notify user %d of cancellation", uid)

    # ── Purge old records ────────────────────────────────────────────────────

    @tasks.loop(hours=24)
    async def purge_loop(self):
        try:
            await self.db.purge_old_inactive_groups(self.config.retention_days)
            logger.info("Old inactive groups purged (retention: %d days).", self.config.retention_days)
        except Exception:
            logger.exception("Error in purge_loop")

    @purge_loop.before_loop
    async def before_purge(self):
        await self.bot.wait_until_ready()
