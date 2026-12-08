"""
GroupCommands cog — slash commands.

/groupfinder  — private dashboard (Create / Join / My Group) plus that
                user's own paged events board. Only the caller sees it.
                Navigation edits the same message.

/showlist     — post the auto-updating public board in the current channel.
                The board pages through every category, three events at a
                time, and has no category filter.
                Every channel that has had /showlist run will receive
                automatic updates whenever groups change.

/findgroup    — shortcut: go straight to Create Group.
/joingroup    — shortcut: go straight to Join Group.
/mygroups     — shortcut: go straight to My Group.
/groupinfo    — show full details and roster for a group by ID.
"""

import logging
import discord
from discord import app_commands
from discord.ext import commands

from ..database import Database
from ..config import Config
from ..ui.embeds import mygroups_embed
from ..ui.paging import DashboardState
from ..ui.views import (
    CREATE_CONTENT,
    HUB_CONTENT,
    CategorySelectView,
    GroupFinderHubView,
    JoinView,
    MyGroupsView,
    filter_joinable,
    icon_url,
)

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
        Sends one ephemeral dashboard:
          Create Group · Join Group · My Group
        and a private copy of the events board.
        The public board in the channel is untouched.
        """
        state = DashboardState()
        view = await GroupFinderHubView.create(
            self.db,
            self.config,
            state,
            interaction.user.id,
            icon_url(interaction.client),
        )
        await interaction.response.send_message(
            content=HUB_CONTENT,
            embeds=view.embeds,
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
        Posts the public board in the current channel.
        Previous and Next update that message. It has no category filter,
        and it refreshes automatically whenever groups change.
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
        view = CategorySelectView(
            self.db,
            self.config,
            DashboardState(),
            interaction.user.id,
        )
        await interaction.response.send_message(
            CREATE_CONTENT,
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
        mine = await self.db.get_user_active_groups(interaction.user.id)
        joinable = filter_joinable(groups, mine)
        view = JoinView(
            joinable,
            self.db,
            self.config,
            DashboardState(),
            interaction.user.id,
        )

        if not joinable:
            await interaction.response.send_message(
                "There are no groups available to join right now.\n"
                "Use `/groupfinder` → **Create Group** to start one!",
                view=view,
                ephemeral=True,
            )
            return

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
        embed = mygroups_embed(groups, interaction.user.display_name)
        view = MyGroupsView(
            groups,
            interaction.user.id,
            self.db,
            self.config,
            DashboardState(),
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
        embed = group_detail_embed(group, member_ids)
        await interaction.response.send_message(embed=embed, ephemeral=True)
