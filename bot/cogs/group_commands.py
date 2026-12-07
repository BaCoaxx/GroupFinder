"""
GroupCommands cog — slash commands.

/groupfinder  — ephemeral hub menu (Create / Join / My Groups).
                Only the caller sees it. The board in the channel is
                a separate read-only display with no buttons.

/showlist     — post the auto-updating board in the current channel.
                The board is a plain embed with no interactive components.
                Every channel that has had /showlist run will receive
                automatic updates whenever groups change.

/findgroup    — shortcut: go straight to Create Group.
/joingroup    — shortcut: go straight to Join Group.
/mygroups     — shortcut: go straight to My Groups.
/groupinfo    — show full details and roster for a group by ID.
"""

import logging
import discord
from discord import app_commands
from discord.ext import commands

from ..database import Database
from ..config import Config
from ..models import GroupStatus
from ..ui.views import CategorySelectView, GroupSelectView, MyGroupsView, GroupFinderHubView
from ..ui.embeds import mygroups_embed

logger = logging.getLogger(__name__)


class GroupCommands(commands.Cog, name="GroupCommands"):
    def __init__(self, bot: commands.Bot, db: Database, config: Config):
        self.bot = bot
        self.db = db
        self.config = config

    # ── /groupfinder  (hub) ──────────────────────────────────────────────────

    @app_commands.command(
        name="groupfinder",
        description="Open the Group Finder menu (only you can see it).",
    )
    @app_commands.guild_only()
    async def groupfinder(self, interaction: discord.Interaction):
        """
        Sends an ephemeral hub with three buttons:
          Create Group · Join Group · My Groups
        The board in the channel is untouched.
        """
        view = GroupFinderHubView(db=self.db, config=self.config)
        await interaction.response.send_message(
            "**Group Finder**\nWhat would you like to do?",
            view=view,
            ephemeral=True,
        )

    # ── /showlist  (post the board) ──────────────────────────────────────────

    @app_commands.command(
        name="showlist",
        description="Post the live Group Finder board in this channel.",
    )
    @app_commands.guild_only()
    async def showlist(self, interaction: discord.Interaction):
        """
        Posts a plain, button-free board embed in the current channel.
        It will update automatically whenever groups change, just like the
        main board in the designated Group Finder channel.
        """
        await interaction.response.defer(ephemeral=True, thinking=True)

        board_cog = interaction.client.cogs.get("BoardCog")
        if not board_cog:
            await interaction.followup.send("❌  Board service unavailable.", ephemeral=True)
            return

        success = await board_cog.post_board_to_channel(interaction.channel)
        if success:
            await interaction.followup.send(
                "✅  Group Finder board posted. It will update automatically.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "❌  Could not post the board. Check that I have permission to send messages here.",
                ephemeral=True,
            )

    # ── /findgroup  (shortcut) ───────────────────────────────────────────────

    @app_commands.command(
        name="findgroup",
        description="Create a new group (shortcut for /groupfinder → Create Group).",
    )
    @app_commands.guild_only()
    async def findgroup(self, interaction: discord.Interaction):
        await self.start_findgroup(interaction)

    async def start_findgroup(self, interaction: discord.Interaction):
        view = CategorySelectView(db=self.db, config=self.config)
        await interaction.response.send_message(
            "**Create a Group**\nSelect the activity category:",
            view=view,
            ephemeral=True,
        )

    # ── /joingroup  (shortcut) ───────────────────────────────────────────────

    @app_commands.command(
        name="joingroup",
        description="Join an existing group (shortcut for /groupfinder → Join Group).",
    )
    @app_commands.guild_only()
    async def joingroup(self, interaction: discord.Interaction):
        await self.start_joingroup(interaction)

    async def start_joingroup(self, interaction: discord.Interaction):
        groups = await self.db.get_active_groups()
        user_group_ids = {
            g.id for g in await self.db.get_user_active_groups(interaction.user.id)
        }
        joinable = [
            g for g in groups
            if g.status not in {GroupStatus.FULL, GroupStatus.STARTED}
            and g.id not in user_group_ids
        ]

        if not joinable:
            await interaction.response.send_message(
                "There are no groups available to join right now.\n"
                "Use `/groupfinder` → **Create Group** to start one!",
                ephemeral=True,
            )
            return

        view = GroupSelectView(groups=joinable, db=self.db, config=self.config)
        await interaction.response.send_message(
            f"**Join a Group**\n{len(joinable)} group(s) available — select one below:",
            view=view,
            ephemeral=True,
        )

    # ── /mygroups  (shortcut) ────────────────────────────────────────────────

    @app_commands.command(
        name="mygroups",
        description="View and manage your groups (shortcut for /groupfinder → My Groups).",
    )
    @app_commands.guild_only()
    async def mygroups(self, interaction: discord.Interaction):
        await self.start_mygroups(interaction)

    async def start_mygroups(self, interaction: discord.Interaction):
        groups = await self.db.get_user_active_groups(interaction.user.id)
        embed = mygroups_embed(groups, interaction.user.display_name, self.config.board_design)

        if not groups:
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        view = MyGroupsView(
            groups=groups,
            user_id=interaction.user.id,
            db=self.db,
            config=self.config,
        )
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    # ── /groupinfo ────────────────────────────────────────────────────────────

    @app_commands.command(
        name="groupinfo",
        description="Show full details and roster for a group by ID.",
    )
    @app_commands.guild_only()
    @app_commands.describe(group_id="The numeric ID shown on the Group Finder board")
    async def groupinfo(self, interaction: discord.Interaction, group_id: int):
        group = await self.db.get_group(group_id)
        if not group:
            await interaction.response.send_message(
                f"❌  No group found with ID **{group_id}**.", ephemeral=True
            )
            return

        member_ids = await self.db.get_member_discord_ids(group_id)
        from ..ui.embeds import group_detail_embed
        embed = group_detail_embed(group, member_ids, self.config.board_design)
        await interaction.response.send_message(embed=embed, ephemeral=True)
