"""
Discord UI View classes.

BoardView         – persistent buttons on the Group Finder board message.
CategorySelectView – ephemeral select for /findgroup category step.
GroupSelectView    – ephemeral select for /joingroup.
MyGroupsView       – ephemeral select + action buttons for /mygroups.
GroupActionView    – creator actions on a specific group.
"""

import discord
import logging
from typing import List

from ..models import Group, GroupStatus, CATEGORIES
from .embeds import CATEGORY_EMOJI

logger = logging.getLogger(__name__)


# ── Board persistent view ────────────────────────────────────────────────────

class BoardView(discord.ui.View):
    """
    Persistent view attached to the Group Finder board message.
    All items have explicit custom_ids so they survive bot restarts.
    """

    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Find Group",
        style=discord.ButtonStyle.primary,
        custom_id="board:findgroup",
        emoji="🔍",
        row=0,
    )
    async def btn_findgroup(self, interaction: discord.Interaction, button: discord.ui.Button):
        cog = interaction.client.cogs.get("GroupCommands")
        if cog:
            await cog.start_findgroup(interaction)
        else:
            await interaction.response.send_message(
                "Use the `/findgroup` command to create a group.", ephemeral=True
            )

    @discord.ui.button(
        label="Join Group",
        style=discord.ButtonStyle.success,
        custom_id="board:joingroup",
        emoji="➕",
        row=0,
    )
    async def btn_joingroup(self, interaction: discord.Interaction, button: discord.ui.Button):
        cog = interaction.client.cogs.get("GroupCommands")
        if cog:
            await cog.start_joingroup(interaction)
        else:
            await interaction.response.send_message(
                "Use the `/joingroup` command to join a group.", ephemeral=True
            )

    @discord.ui.button(
        label="My Groups",
        style=discord.ButtonStyle.secondary,
        custom_id="board:mygroups",
        emoji="📂",
        row=0,
    )
    async def btn_mygroups(self, interaction: discord.Interaction, button: discord.ui.Button):
        cog = interaction.client.cogs.get("GroupCommands")
        if cog:
            await cog.start_mygroups(interaction)
        else:
            await interaction.response.send_message(
                "Use the `/mygroups` command.", ephemeral=True
            )

    @discord.ui.button(
        label="Refresh",
        style=discord.ButtonStyle.secondary,
        custom_id="board:refresh",
        emoji="🔄",
        row=0,
    )
    async def btn_refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer(ephemeral=True)
        board_cog = interaction.client.cogs.get("BoardCog")
        if board_cog:
            await board_cog.update_board()
        await interaction.followup.send("✅  Board refreshed.", ephemeral=True)


# ── Category selection ───────────────────────────────────────────────────────

class CategorySelectView(discord.ui.View):
    """First step of /findgroup: choose a category before the modal opens."""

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
    """Presents a dropdown of active groups for /joingroup."""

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
            if g.maximum_players:
                players = f"{g.member_count}/{g.maximum_players}"
            else:
                players = f"{g.member_count} joined"
            label = g.title[:90]
            desc = (
                f"{g.category} · "
                f"{g.event_datetime_utc.strftime('%d %b %H:%M UTC')} · "
                f"{players}"
            )[:100]
            options.append(
                discord.SelectOption(
                    label=label,
                    value=str(g.id),
                    description=desc,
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
    """
    Shows the user's active groups and lets them select one for further actions.
    """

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
        self.groups_map = {g.id: g for g in groups}

        options = []
        for g in groups[:25]:
            cat_emoji = CATEGORY_EMOJI.get(g.category, "🎮")
            is_creator = "👑 " if g.creator_discord_id == user_id else ""
            options.append(
                discord.SelectOption(
                    label=f"{is_creator}{g.title}"[:90],
                    value=str(g.id),
                    description=f"{g.category} · {g.event_datetime_utc.strftime('%d %b %H:%M UTC')}"[:100],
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

        # Check if server owner
        guild = interaction.guild
        is_owner = guild is not None and guild.owner_id == self.user_id

        from .embeds import group_detail_embed
        embed = group_detail_embed(group, member_ids, self.config.board_design)
        view = GroupActionView(group, self.user_id, is_creator, is_owner, self.db, self.config)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


# ── Group action buttons ─────────────────────────────────────────────────────

class GroupActionView(discord.ui.View):
    """
    Action buttons shown after selecting a specific group in /mygroups.
    Creator-only buttons are only added when the user is the creator (or server owner).
    """

    def __init__(self, group: Group, user_id: int, is_creator: bool, is_owner: bool, db, config):
        super().__init__(timeout=180)
        self.group = group
        self.user_id = user_id
        self.db = db
        self.config = config
        self.can_manage = is_creator or is_owner

        # All members get "Leave"
        self.add_item(LeaveButton(group, user_id, db, config, is_creator))

        # Creators / server owner get Edit and Cancel
        if self.can_manage:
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
            # Creator leaving = cancel prompt
            await interaction.response.send_message(
                "⚠️  You are the creator. Use **Cancel Group** to disband it, "
                "or use **Edit** to transfer leadership (not yet supported).\n"
                "If you just want to remove yourself while keeping the group, "
                "note that cancellation will notify all members.",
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
        await interaction.followup.send(
            embed=group_left_embed(self.group), ephemeral=True
        )


class EditButton(discord.ui.Button):
    def __init__(self, group: Group, db, config):
        super().__init__(label="Edit Group", style=discord.ButtonStyle.primary, emoji="✏️")
        self.group = group
        self.db = db
        self.config = config

    async def callback(self, interaction: discord.Interaction):
        from .modals import EditGroupModal
        modal = EditGroupModal(group=self.group, db=self.db, config=self.config)
        await interaction.response.send_modal(modal)


class CancelButton(discord.ui.Button):
    def __init__(self, group: Group, db, config):
        super().__init__(label="Cancel Group", style=discord.ButtonStyle.danger, emoji="❌")
        self.group = group
        self.db = db
        self.config = config

    async def callback(self, interaction: discord.Interaction):
        # Permission re-check server-side
        guild = interaction.guild
        is_owner = guild is not None and guild.owner_id == interaction.user.id
        is_creator = self.group.creator_discord_id == interaction.user.id

        if not is_creator and not is_owner:
            await interaction.response.send_message(
                "❌  Only the group creator or the server owner can cancel a group.",
                ephemeral=True,
            )
            return

        from .modals import CancelGroupModal
        modal = CancelGroupModal(group=self.group, db=self.db, config=self.config)
        await interaction.response.send_modal(modal)
