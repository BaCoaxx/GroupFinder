"""
Discord UI View classes.

GroupFinderHubView  – ephemeral hub shown by /groupfinder.
                      Buttons edit the message in-place so the whole
                      interaction stays in one private thread.
CategorySelectView  – ephemeral select for the Create Group step.
GroupSelectView     – ephemeral select for the Join Group step.
MyGroupsView        – ephemeral select + action buttons for My Groups.
GroupActionView     – creator/owner actions on a specific group.
"""

import discord
import logging
from typing import List

from ..models import Group, GroupStatus, CATEGORIES
from .embeds import CATEGORY_EMOJI

logger = logging.getLogger(__name__)


# ── /groupfinder ephemeral hub ────────────────────────────────────────────────

class GroupFinderHubView(discord.ui.View):
    """
    Three-button hub shown only to the person who typed /groupfinder.
    Each button edits the same ephemeral message in-place so it stays tidy.
    The board in the channel is completely separate and has no buttons.
    """

    def __init__(self, db, config):
        super().__init__(timeout=300)
        self.db = db
        self.config = config

    @discord.ui.button(
        label="Create Group",
        style=discord.ButtonStyle.primary,
        emoji="🔍",
        row=0,
    )
    async def btn_create(self, interaction: discord.Interaction, button: discord.ui.Button):
        # Synchronous — no DB needed. Edit the hub message to show the category dropdown.
        view = CategorySelectView(db=self.db, config=self.config)
        await interaction.response.edit_message(
            content="**Create a Group**\nSelect the activity category:",
            view=view,
        )

    @discord.ui.button(
        label="Join Group",
        style=discord.ButtonStyle.success,
        emoji="➕",
        row=0,
    )
    async def btn_join(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()

        groups = await self.db.get_active_groups()
        # Exclude full/started groups and ones the user is already in
        user_group_ids = {
            g.id for g in await self.db.get_user_active_groups(interaction.user.id)
        }
        joinable = [
            g for g in groups
            if g.status not in {GroupStatus.FULL, GroupStatus.STARTED}
            and g.id not in user_group_ids
        ]

        if not joinable:
            await interaction.edit_original_response(
                content=(
                    "**No groups available to join right now.**\n"
                    "Use **Create Group** to start one!"
                ),
                view=None,
            )
            return

        view = GroupSelectView(groups=joinable, db=self.db, config=self.config)
        await interaction.edit_original_response(
            content=f"**Join a Group**\n{len(joinable)} group(s) available — select one below:",
            view=view,
        )

    @discord.ui.button(
        label="My Groups",
        style=discord.ButtonStyle.secondary,
        emoji="📂",
        row=0,
    )
    async def btn_mygroups(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()

        groups = await self.db.get_user_active_groups(interaction.user.id)
        from .embeds import mygroups_embed
        embed = mygroups_embed(groups, interaction.user.display_name, self.config.board_design)

        if not groups:
            await interaction.edit_original_response(content="", embed=embed, view=None)
            return

        view = MyGroupsView(
            groups=groups,
            user_id=interaction.user.id,
            db=self.db,
            config=self.config,
        )
        await interaction.edit_original_response(content="", embed=embed, view=view)


# ── Category selection ───────────────────────────────────────────────────────

class CategorySelectView(discord.ui.View):
    """Category dropdown — first step of the Create Group flow."""

    def __init__(self, db, config):
        super().__init__(timeout=120)
        self.db = db
        self.config = config
        self.add_item(CategorySelect(db, config))


class CategorySelect(discord.ui.Select):
    def __init__(self, db, config):
        self.db = db
        self.config = config
        options = [
            discord.SelectOption(label=cat, value=cat, emoji=CATEGORY_EMOJI.get(cat, "🎮"))
            for cat in CATEGORIES
        ]
        super().__init__(
            placeholder="Select activity category…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        from .modals import CreateGroupModal
        category = self.values[0]
        modal = CreateGroupModal(category=category, db=self.db, config=self.config)
        await interaction.response.send_modal(modal)


# ── Join group selection ─────────────────────────────────────────────────────

class GroupSelectView(discord.ui.View):
    """Group dropdown — shown during the Join Group flow."""

    def __init__(self, groups: List[Group], db, config):
        super().__init__(timeout=120)
        self.db = db
        self.config = config
        self.add_item(GroupSelect(groups, db, config))


class GroupSelect(discord.ui.Select):
    def __init__(self, groups: List[Group], db, config):
        self.db = db
        self.config = config

        options = []
        for g in groups[:25]:
            cat_emoji = CATEGORY_EMOJI.get(g.category, "🎮")
            players = (
                f"{g.member_count}/{g.maximum_players}"
                if g.maximum_players
                else f"{g.member_count} joined"
            )
            options.append(
                discord.SelectOption(
                    label=g.title[:90],
                    value=str(g.id),
                    description=(
                        f"{g.category} · "
                        f"{g.event_datetime_utc.strftime('%d %b %H:%M UTC')} · "
                        f"{players}"
                    )[:100],
                    emoji=cat_emoji,
                )
            )

        super().__init__(
            placeholder="Choose a group to join…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        group_id = int(self.values[0])

        try:
            added = await self.db.add_member(group_id, interaction.user.id)
        except ValueError as exc:
            await interaction.followup.send(f"❌  {exc}", ephemeral=True)
            return
        except Exception as exc:
            logger.exception("Error adding member")
            await interaction.followup.send(f"❌  Unexpected error: {exc}", ephemeral=True)
            return

        if not added:
            await interaction.followup.send(
                "⚠️  You are already a member of this group.", ephemeral=True
            )
            return

        group = await self.db.get_group(group_id)
        board_cog = interaction.client.cogs.get("BoardCog")
        if board_cog:
            await board_cog.schedule_board_update()

        from .embeds import group_joined_embed
        await interaction.followup.send(
            embed=group_joined_embed(group, self.config.board_design),
            ephemeral=True,
        )


# ── My Groups view ───────────────────────────────────────────────────────────

class MyGroupsView(discord.ui.View):
    """Group dropdown for /mygroups — select a group to manage."""

    def __init__(self, groups: List[Group], user_id: int, db, config):
        super().__init__(timeout=180)
        self.db = db
        self.config = config
        self.user_id = user_id
        self.groups = groups

        if groups:
            self.add_item(MyGroupSelect(groups, user_id, db, config))


class MyGroupSelect(discord.ui.Select):
    def __init__(self, groups: List[Group], user_id: int, db, config):
        self.db = db
        self.config = config
        self.user_id = user_id

        options = []
        for g in groups[:25]:
            cat_emoji = CATEGORY_EMOJI.get(g.category, "🎮")
            is_creator = "👑 " if g.creator_discord_id == user_id else ""
            options.append(
                discord.SelectOption(
                    label=f"{is_creator}{g.title}"[:90],
                    value=str(g.id),
                    description=(
                        f"{g.category} · "
                        f"{g.event_datetime_utc.strftime('%d %b %H:%M UTC')}"
                    )[:100],
                    emoji=cat_emoji,
                )
            )

        super().__init__(
            placeholder="Select a group to manage…",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        group_id = int(self.values[0])
        group = await self.db.get_group(group_id)
        if not group or group.status not in {
            GroupStatus.OPEN, GroupStatus.FULL, GroupStatus.READY, GroupStatus.STARTED
        }:
            await interaction.response.send_message(
                "⚠️  This group is no longer active.", ephemeral=True
            )
            return

        member_ids = await self.db.get_member_discord_ids(group_id)
        is_creator = group.creator_discord_id == self.user_id
        guild = interaction.guild
        is_owner = guild is not None and guild.owner_id == self.user_id

        from .embeds import group_detail_embed
        embed = group_detail_embed(group, member_ids, self.config.board_design)
        view = GroupActionView(group, self.user_id, is_creator, is_owner, self.db, self.config)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ── Group action buttons ─────────────────────────────────────────────────────

class GroupActionView(discord.ui.View):
    """
    Leave / Edit / Cancel buttons for a specific group.
    Edit and Cancel are only shown to the group creator or server owner.
    """

    def __init__(self, group: Group, user_id: int, is_creator: bool, is_owner: bool, db, config):
        super().__init__(timeout=180)
        self.group = group
        self.user_id = user_id
        self.db = db
        self.config = config

        self.add_item(LeaveButton(group, user_id, db, config, is_creator))
        if is_creator or is_owner:
            self.add_item(EditButton(group, db, config))
            self.add_item(CancelButton(group, db, config))


class LeaveButton(discord.ui.Button):
    def __init__(self, group: Group, user_id: int, db, config, is_creator: bool):
        label = "Disband Group" if is_creator else "Leave Group"
        super().__init__(
            label=label,
            style=discord.ButtonStyle.danger if is_creator else discord.ButtonStyle.secondary,
            emoji="👋",
        )
        self.group = group
        self.user_id = user_id
        self.db = db
        self.config = config
        self.is_creator = is_creator

    async def callback(self, interaction: discord.Interaction):
        if self.is_creator:
            await interaction.response.send_message(
                "⚠️  You are the creator. Use **Cancel Group** to disband it.",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        removed = await self.db.remove_member(self.group.id, self.user_id)
        if not removed:
            await interaction.followup.send("⚠️  You are not in this group.", ephemeral=True)
            return

        board_cog = interaction.client.cogs.get("BoardCog")
        if board_cog:
            await board_cog.schedule_board_update()

        from .embeds import group_left_embed
        await interaction.followup.send(embed=group_left_embed(self.group), ephemeral=True)


class EditButton(discord.ui.Button):
    def __init__(self, group: Group, db, config):
        super().__init__(label="Edit Group", style=discord.ButtonStyle.primary, emoji="✏️")
        self.group = group
        self.db = db
        self.config = config

    async def callback(self, interaction: discord.Interaction):
        from .modals import EditGroupModal
        await interaction.response.send_modal(
            EditGroupModal(group=self.group, db=self.db, config=self.config)
        )


class CancelButton(discord.ui.Button):
    def __init__(self, group: Group, db, config):
        super().__init__(label="Cancel Group", style=discord.ButtonStyle.danger, emoji="❌")
        self.group = group
        self.db = db
        self.config = config

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        is_owner   = guild is not None and guild.owner_id == interaction.user.id
        is_creator = self.group.creator_discord_id == interaction.user.id

        if not is_creator and not is_owner:
            await interaction.response.send_message(
                "❌  Only the group creator or the server owner can cancel a group.",
                ephemeral=True,
            )
            return

        from .modals import CancelGroupModal
        await interaction.response.send_modal(
            CancelGroupModal(group=self.group, db=self.db, config=self.config)
        )
