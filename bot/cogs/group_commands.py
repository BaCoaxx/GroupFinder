"""
GroupCommands cog — slash commands: /findgroup, /joingroup, /mygroups.

Each command also has a matching start_* method that the BoardView buttons call,
so the button and slash command paths share the same logic.
"""

import logging
import discord
from discord import app_commands
from discord.ext import commands

from ..database import Database
from ..config import Config
from ..models import GroupStatus
from ..ui.views import CategorySelectView, GroupSelectView, MyGroupsView
from ..ui.embeds import mygroups_embed

logger = logging.getLogger(__name__)


class GroupCommands(commands.Cog, name="GroupCommands"):
    def __init__(self, bot: commands.Bot, db: Database, config: Config):
        self.bot = bot
        self.db = db
        self.config = config

    # ── /findgroup ───────────────────────────────────────────────────────────

    @app_commands.command(
        name="findgroup",
        description="Create a new group and post it to the Group Finder board.",
    )
    @app_commands.guild_only()
    async def findgroup(self, interaction: discord.Interaction):
        await self.start_findgroup(interaction)

    async def start_findgroup(self, interaction: discord.Interaction):
        view = CategorySelectView(db=self.db, config=self.config)
        await interaction.response.send_message(
            "**Create a Group**\nFirst, select the activity category:",
            view=view,
            ephemeral=True,
        )

    # ── /joingroup ───────────────────────────────────────────────────────────

    @app_commands.command(
        name="joingroup",
        description="Browse and join an active group.",
    )
    @app_commands.guild_only()
    async def joingroup(self, interaction: discord.Interaction):
        await self.start_joingroup(interaction)

    async def start_joingroup(self, interaction: discord.Interaction):
        groups = await self.db.get_active_groups()

        # Filter out full groups or groups user is already in
        joinable = []
        for g in groups:
            if g.status == GroupStatus.FULL:
                continue
            if g.status == GroupStatus.STARTED:
                continue
            if await self.db.is_member(g.id, interaction.user.id):
                continue
            joinable.append(g)

        if not joinable:
            await interaction.response.send_message(
                "There are no groups available to join right now.\n"
                "Use `/findgroup` to create one!",
                ephemeral=True,
            )
            return

        view = GroupSelectView(groups=joinable, db=self.db, config=self.config)
        await interaction.response.send_message(
            f"**Join a Group**\n{len(joinable)} group(s) available — select one below:",
            view=view,
            ephemeral=True,
        )

    # ── /mygroups ────────────────────────────────────────────────────────────

    @app_commands.command(
        name="mygroups",
        description="View and manage the groups you are in or have created.",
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

    # ── /groupinfo (bonus utility) ────────────────────────────────────────────

    @app_commands.command(
        name="groupinfo",
        description="Show full details and roster for a specific group by ID.",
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
