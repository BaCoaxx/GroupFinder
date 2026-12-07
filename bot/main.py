"""
Entry point for the Group Finder Discord bot.

Startup sequence:
  1. Load Config from environment variables.
  2. Connect to SQLite database.
  3. Set up the Bot instance with correct intents.
  4. Load all Cogs.
  5. Sync app commands to the configured guild.
  6. Start the event loop (bot.run).

Graceful shutdown:
  SIGTERM / KeyboardInterrupt → bot.close() → database.close().
"""

import asyncio
import logging
import os
import sys

import discord
from discord.ext import commands

from .config import Config
from .database import Database
from .cogs.board_cog import BoardCog
from .cogs.group_commands import GroupCommands
from .cogs.task_cog import TaskCog
from .ui.views import BoardView

# ── Logging setup ────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)

# Suppress noisy discord.py internals below WARNING
logging.getLogger("discord.http").setLevel(logging.WARNING)
logging.getLogger("discord.gateway").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


# ── Bot class ─────────────────────────────────────────────────────────────────

class GroupFinderBot(commands.Bot):
    def __init__(self, config: Config, db: Database):
        intents = discord.Intents.default()
        intents.members = True  # Needed to fetch member info for DMs

        super().__init__(
            command_prefix="!gf-",  # Prefix commands disabled; slash commands only
            intents=intents,
            help_command=None,
        )
        self.config = config
        self.db = db

    async def setup_hook(self):
        """Called once after login, before on_ready. Load cogs and sync commands."""
        await self.db.connect()

        # Register the persistent board view before syncing commands
        self.add_view(BoardView())

        # Load cogs
        await self.add_cog(BoardCog(self, self.db, self.config))
        await self.add_cog(GroupCommands(self, self.db, self.config))
        await self.add_cog(TaskCog(self, self.db, self.config))

        # Sync slash commands to the configured guild for instant availability.
        # To deploy globally instead, replace the guild kwarg with None (up to 1 h propagation).
        guild = discord.Object(id=self.config.guild_id)
        self.tree.copy_global_to(guild=guild)
        try:
            synced = await self.tree.sync(guild=guild)
            logger.info("Synced %d application command(s) to guild %d.", len(synced), self.config.guild_id)
        except discord.Forbidden:
            logger.error(
                "Cannot sync commands — missing 'applications.commands' scope. "
                "Re-invite the bot with the correct OAuth2 scopes."
            )
        except Exception:
            logger.exception("Failed to sync application commands")

    async def on_ready(self):
        logger.info("Logged in as %s (ID: %d)", self.user, self.user.id)
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name="the Group Finder board",
            )
        )

    async def on_guild_unavailable(self, guild: discord.Guild):
        logger.warning("Guild %d is unavailable.", guild.id)

    async def close(self):
        logger.info("Shutting down bot…")
        await self.db.close()
        await super().close()


# ── Main entry point ──────────────────────────────────────────────────────────

async def main():
    try:
        config = Config()
    except ValueError as exc:
        logger.critical("Configuration error: %s", exc)
        sys.exit(1)

    db = Database(config.database_path)
    bot = GroupFinderBot(config=config, db=db)

    async with bot:
        await bot.start(config.discord_token)


def run():
    asyncio.run(main())


if __name__ == "__main__":
    run()
