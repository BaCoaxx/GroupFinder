"""
Discord UI views.

GroupFinderHubView  – ephemeral /groupfinder dashboard. Create, Join, and
                      My Group edit this same private message. The home
                      screen also shows that user's events board, with a
                      category filter and pages of three.
CategorySelectView  – category dropdown for Create Group, with Back.
JoinView            – join dropdown, with Back to the dashboard.
MyGroupsView        – the user's groups, with Back to the dashboard.
GroupActionView     – leave / edit / cancel for one group.
PublicBoardView     – Previous / Next on the public /showlist board.
                      No category filter.
"""

import logging
from typing import List, Optional

import discord

from ..models import CATEGORIES, Group, GroupStatus
from .embeds import CATEGORY_EMOJI, build_board_embeds, mygroups_embed
from .paging import ALL_EVENTS, DashboardState

logger = logging.getLogger(__name__)

HUB_CONTENT = "**Group Finder**\nWhat would you like to do?"
CREATE_CONTENT = "**Create a Group**\nSelect the activity category:"


def icon_url(client) -> Optional[str]:
    user = getattr(client, "user", None)
    if user is None:
        return None
    try:
        return user.display_avatar.url
    except Exception:
        return None


def filter_joinable(groups: List[Group], user_groups: List[Group]) -> List[Group]:
    """Open groups the user is not already in."""
    joined = {group.id for group in user_groups}
    return [
        group for group in groups
        if group.status not in {GroupStatus.FULL, GroupStatus.STARTED}
        and group.id not in joined
    ]


async def acknowledge(interaction: discord.Interaction) -> bool:
    """Ack a component interaction so the same message can be edited."""
    if interaction.response.is_done():
        return True
    try:
        await interaction.response.defer()
        return True
    except discord.InteractionResponded:
        return True
    except discord.HTTPException as exc:
        logger.warning("Could not acknowledge interaction: %s", exc)
        return False


async def edit_interaction(interaction: discord.Interaction, **kwargs) -> bool:
    """Edit the message that produced this interaction."""
    view = kwargs.get("view")
    # Remember the latest interaction so a timeout can disable the controls.
    if view is not None and hasattr(view, "owner_id"):
        view._interaction = interaction
    try:
        if interaction.response.is_done():
            await interaction.edit_original_response(**kwargs)
        else:
            await interaction.response.edit_message(**kwargs)
        return True
    except discord.NotFound:
        logger.info("Interaction message no longer exists.")
    except discord.HTTPException as exc:
        logger.warning("Could not update interaction message: %s", exc)
    return False


async def edit_or_followup(interaction: discord.Interaction, **kwargs) -> bool:
    """Update the source message, or send one private fallback if that fails.

    Used by modals. Component and modal submits update the message already
    on screen. A new ephemeral message is only a fallback when Discord will
    not accept the edit.
    """
    if not interaction.response.is_done():
        try:
            await interaction.response.defer()
        except discord.InteractionResponded:
            pass
        except discord.HTTPException as exc:
            logger.warning("Could not defer interaction: %s", exc)
            return False

    if await edit_interaction(interaction, **kwargs):
        return True

    try:
        await interaction.followup.send(ephemeral=True, **kwargs)
        return True
    except discord.HTTPException as exc:
        logger.warning("Could not deliver interaction update: %s", exc)
        return False


def _stop(view: Optional[discord.ui.View]) -> None:
    if view is not None and not view.is_finished():
        view.stop()


class PrivateView(discord.ui.View):
    """Ephemeral dashboard view. Only the user who opened it can use it."""

    def __init__(self, owner_id: int, timeout: float = 600):
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.db = None
        self.config = None
        self.state = DashboardState()
        self._interaction: Optional[discord.Interaction] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        self._interaction = interaction
        if interaction.user.id == self.owner_id:
            return True
        try:
            await interaction.response.send_message(
                "This menu is only for the person who opened it.",
                ephemeral=True,
            )
        except discord.HTTPException:
            logger.info("Rejected a dashboard click but could not tell the user.")
        return False

    async def on_timeout(self) -> None:
        for child in self.children:
            child.disabled = True
        interaction = self._interaction
        if interaction is None:
            logger.info("Dashboard timed out for user %s.", self.owner_id)
            return
        try:
            await interaction.edit_original_response(view=self)
        except discord.HTTPException as exc:
            logger.info("Dashboard timed out and could not be disabled: %s", exc)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        logger.exception("Dashboard error on %s", getattr(item, "label", item))
        try:
            if interaction.response.is_done():
                await interaction.followup.send(
                    "Something went wrong. Please run `/groupfinder` again.",
                    ephemeral=True,
                )
            else:
                await interaction.response.send_message(
                    "Something went wrong. Please run `/groupfinder` again.",
                    ephemeral=True,
                )
        except discord.HTTPException:
            logger.warning("Could not report a dashboard error to the user.")


# ── Shared navigation ────────────────────────────────────────────────────────

class BackButton(discord.ui.Button):
    def __init__(self, destination: str = "home", row: int = 1):
        super().__init__(label="Back", style=discord.ButtonStyle.secondary, row=row)
        self.destination = destination

    async def callback(self, interaction: discord.Interaction):
        view: PrivateView = self.view
        if not await acknowledge(interaction):
            return
        if self.destination == "mygroups":
            ok = await show_my_groups(interaction, view)
        else:
            ok = await show_home(interaction, view)
        if ok:
            _stop(view)


class ResultView(PrivateView):
    """Confirmation screen with a single Back button."""

    def __init__(self, db, config, state: DashboardState, owner_id: int, destination: str = "home"):
        super().__init__(owner_id)
        self.db = db
        self.config = config
        self.state = state
        self.add_item(BackButton(destination=destination, row=0))


async def show_home(interaction: discord.Interaction, view: PrivateView) -> bool:
    home = await GroupFinderHubView.create(
        view.db,
        view.config,
        view.state,
        view.owner_id,
        icon_url(interaction.client),
    )
    return await edit_interaction(
        interaction,
        content=HUB_CONTENT,
        embeds=home.embeds,
        view=home,
    )


async def show_my_groups(interaction: discord.Interaction, view: PrivateView) -> bool:
    groups = await view.db.get_user_active_groups(view.owner_id)
    embed = mygroups_embed(groups, interaction.user.display_name)
    new = MyGroupsView(groups, view.owner_id, view.db, view.config, view.state)
    return await edit_interaction(interaction, content=None, embeds=[embed], view=new)


# ── Home dashboard buttons ───────────────────────────────────────────────────

class _CreateButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Create Group",
            style=discord.ButtonStyle.primary,
            emoji="🔍",
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        view: GroupFinderHubView = self.view
        if not await acknowledge(interaction):
            return
        new = CategorySelectView(view.db, view.config, view.state, view.owner_id)
        ok = await edit_interaction(
            interaction,
            content=CREATE_CONTENT,
            embeds=[],
            view=new,
        )
        if ok:
            _stop(view)


class _JoinButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="Join Group",
            style=discord.ButtonStyle.success,
            emoji="➕",
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        view: GroupFinderHubView = self.view
        if not await acknowledge(interaction):
            return
        ok = await show_join(interaction, view)
        if ok:
            _stop(view)


class _MyGroupButton(discord.ui.Button):
    def __init__(self):
        super().__init__(
            label="My Group",
            style=discord.ButtonStyle.secondary,
            emoji="📂",
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        view: GroupFinderHubView = self.view
        if not await acknowledge(interaction):
            return
        ok = await show_my_groups(interaction, view)
        if ok:
            _stop(view)


class _CategoryFilter(discord.ui.Select):
    def __init__(self, state: DashboardState):
        options = [
            discord.SelectOption(
                label="All Events",
                value=ALL_EVENTS,
                emoji="📋",
                default=state.category is None,
            )
        ]
        for category in CATEGORIES:
            options.append(
                discord.SelectOption(
                    label=category,
                    value=category,
                    emoji=CATEGORY_EMOJI.get(category, "🎮"),
                    default=state.category == category,
                )
            )
        placeholder = "All Events" if state.category is None else state.category
        super().__init__(
            placeholder=placeholder,
            min_values=1,
            max_values=1,
            options=options,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction):
        view: GroupFinderHubView = self.view
        if not await acknowledge(interaction):
            return
        view.state.set_category(self.values[0])
        ok = await show_home(interaction, view)
        if ok:
            _stop(view)


class _DashPageButton(discord.ui.Button):
    def __init__(self, delta: int, disabled: bool):
        super().__init__(
            label="Previous" if delta < 0 else "Next",
            style=discord.ButtonStyle.secondary,
            emoji="◀" if delta < 0 else "▶",
            disabled=disabled,
            row=2,
        )
        self.delta = delta

    async def callback(self, interaction: discord.Interaction):
        view: GroupFinderHubView = self.view
        if not await acknowledge(interaction):
            return
        view.state.shift_page(self.delta)
        ok = await show_home(interaction, view)
        if ok:
            _stop(view)


class GroupFinderHubView(PrivateView):
    """
    Private /groupfinder dashboard.

    The home screen keeps Create / Join / My Group and a paged events board.
    Choosing a category or a page edits this message instead of posting another.
    """

    def __init__(self, db, config, state: DashboardState, owner_id: int, rendered):
        super().__init__(owner_id)
        self.db = db
        self.config = config
        self.state = state
        self.embeds = rendered.embeds
        self.add_item(_CreateButton())
        self.add_item(_JoinButton())
        self.add_item(_MyGroupButton())
        self.add_item(_CategoryFilter(state))
        self.add_item(_DashPageButton(-1, disabled=rendered.page <= 0))
        self.add_item(_DashPageButton(1, disabled=rendered.page >= rendered.total_pages - 1 or rendered.total == 0))

    @classmethod
    async def create(cls, db, config, state: DashboardState, owner_id: int, icon: Optional[str] = None):
        groups = await db.get_active_groups()
        rendered = build_board_embeds(
            groups,
            icon_url=icon,
            page=state.page,
            category=state.category,
        )
        state.page = rendered.page
        return cls(db, config, state, owner_id, rendered)


async def show_join(interaction: discord.Interaction, view: PrivateView) -> bool:
    groups = await view.db.get_active_groups()
    mine = await view.db.get_user_active_groups(view.owner_id)
    joinable = filter_joinable(groups, mine)
    if not joinable:
        content = (
            "**No groups available to join right now.**\n"
            "Use **Create Group** to start one!"
        )
    else:
        content = f"**Join a Group**\n{len(joinable)} group(s) available — select one below:"
    new = JoinView(joinable, view.db, view.config, view.state, view.owner_id)
    return await edit_interaction(interaction, content=content, embeds=[], view=new)


# ── Create Group ─────────────────────────────────────────────────────────────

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
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        from .modals import CreateGroupModal

        view: CategorySelectView = self.view
        try:
            await interaction.response.send_modal(
                CreateGroupModal(
                    category=self.values[0],
                    db=self.db,
                    config=self.config,
                    state=view.state,
                    owner_id=view.owner_id,
                    source_view=view,
                )
            )
        except discord.HTTPException as exc:
            logger.warning("Could not open the create form: %s", exc)


class CategorySelectView(PrivateView):
    """Category dropdown — first step of Create Group."""

    def __init__(self, db, config, state: DashboardState, owner_id: int):
        super().__init__(owner_id)
        self.db = db
        self.config = config
        self.state = state
        self.add_item(CategorySelect(db, config))
        self.add_item(BackButton(destination="home", row=1))


# ── Join Group ───────────────────────────────────────────────────────────────

class GroupSelect(discord.ui.Select):
    def __init__(self, groups: List[Group], db, config):
        self.db = db
        self.config = config

        options = []
        for group in groups[:25]:
            players = (
                f"{group.member_count}/{group.maximum_players}"
                if group.maximum_players
                else f"{group.member_count} joined"
            )
            options.append(
                discord.SelectOption(
                    label=group.title[:90],
                    value=str(group.id),
                    description=(
                        f"{group.category} · "
                        f"{group.event_datetime_utc.strftime('%d %b %H:%M UTC')} · "
                        f"{players}"
                    )[:100],
                    emoji=CATEGORY_EMOJI.get(group.category, "🎮"),
                )
            )

        super().__init__(
            placeholder="Choose a group to join…",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        view: JoinView = self.view
        if not await acknowledge(interaction):
            return

        group_id = int(self.values[0])
        try:
            added = await self.db.add_member(group_id, interaction.user.id)
        except ValueError as exc:
            await edit_interaction(interaction, content=f"❌  {exc}", view=view)
            return
        except Exception as exc:
            logger.exception("Error adding member")
            await edit_interaction(interaction, content=f"❌  Unexpected error: {exc}", view=view)
            return

        if not added:
            await edit_interaction(
                interaction,
                content="⚠️  You are already a member of this group.",
                view=view,
            )
            return

        group = await self.db.get_group(group_id)
        board_cog = interaction.client.cogs.get("BoardCog")
        if board_cog:
            await board_cog.schedule_board_update()

        from .embeds import group_joined_embed

        groups = await self.db.get_active_groups()
        mine = await self.db.get_user_active_groups(interaction.user.id)
        joinable = filter_joinable(groups, mine)
        new = JoinView(joinable, self.db, self.config, view.state, view.owner_id)
        content = None
        if not joinable:
            content = "**No other groups available to join right now.**"
        ok = await edit_interaction(
            interaction,
            content=content,
            embeds=[group_joined_embed(group)],
            view=new,
        )
        if ok:
            _stop(view)


class JoinView(PrivateView):
    """Join dropdown. Back returns to the main dashboard."""

    def __init__(self, groups: List[Group], db, config, state: DashboardState, owner_id: int):
        super().__init__(owner_id)
        self.db = db
        self.config = config
        self.state = state
        if groups:
            self.add_item(GroupSelect(groups, db, config))
            self.add_item(BackButton(destination="home", row=1))
        else:
            self.add_item(BackButton(destination="home", row=0))


# ── My Group ─────────────────────────────────────────────────────────────────

class MyGroupSelect(discord.ui.Select):
    def __init__(self, groups: List[Group], user_id: int, db, config):
        self.db = db
        self.config = config
        self.user_id = user_id

        options = []
        for group in groups[:25]:
            is_creator = "👑 " if group.creator_discord_id == user_id else ""
            options.append(
                discord.SelectOption(
                    label=f"{is_creator}{group.title}"[:90],
                    value=str(group.id),
                    description=(
                        f"{group.category} · "
                        f"{group.event_datetime_utc.strftime('%d %b %H:%M UTC')}"
                    )[:100],
                    emoji=CATEGORY_EMOJI.get(group.category, "🎮"),
                )
            )

        super().__init__(
            placeholder="Select a group to manage…",
            min_values=1,
            max_values=1,
            options=options,
            row=0,
        )

    async def callback(self, interaction: discord.Interaction):
        view: MyGroupsView = self.view
        if not await acknowledge(interaction):
            return

        group_id = int(self.values[0])
        group = await self.db.get_group(group_id)
        if not group or group.status not in {
            GroupStatus.OPEN, GroupStatus.FULL, GroupStatus.READY, GroupStatus.STARTED
        }:
            await edit_interaction(
                interaction,
                content="⚠️  This group is no longer active.",
                embeds=[],
                view=view,
            )
            return

        member_ids = await self.db.get_member_discord_ids(group_id)
        is_creator = group.creator_discord_id == self.user_id
        guild = interaction.guild
        is_owner = guild is not None and guild.owner_id == self.user_id

        from .embeds import group_detail_embed

        embed = group_detail_embed(group, member_ids)
        new = GroupActionView(
            group, self.user_id, is_creator, is_owner, self.db, self.config, view.state,
        )
        ok = await edit_interaction(interaction, content=None, embeds=[embed], view=new)
        if ok:
            _stop(view)


class MyGroupsView(PrivateView):
    """Groups the user belongs to. Back returns to the main dashboard."""

    def __init__(self, groups: List[Group], user_id: int, db, config, state: DashboardState):
        super().__init__(user_id)
        self.db = db
        self.config = config
        self.state = state
        if groups:
            self.add_item(MyGroupSelect(groups, user_id, db, config))
            self.add_item(BackButton(destination="home", row=1))
        else:
            self.add_item(BackButton(destination="home", row=0))


# ── Group actions ────────────────────────────────────────────────────────────

class LeaveButton(discord.ui.Button):
    def __init__(self, group: Group, user_id: int, db, config, is_creator: bool):
        label = "Disband Group" if is_creator else "Leave Group"
        super().__init__(
            label=label,
            style=discord.ButtonStyle.danger if is_creator else discord.ButtonStyle.secondary,
            emoji="👋",
            row=0,
        )
        self.group = group
        self.user_id = user_id
        self.db = db
        self.config = config
        self.is_creator = is_creator

    async def callback(self, interaction: discord.Interaction):
        if self.is_creator:
            try:
                await interaction.response.send_message(
                    "⚠️  You are the creator. Use **Cancel Group** to disband it.",
                    ephemeral=True,
                )
            except discord.HTTPException as exc:
                logger.warning("Could not send the creator warning: %s", exc)
            return

        view: GroupActionView = self.view
        if not await acknowledge(interaction):
            return

        removed = await self.db.remove_member(self.group.id, self.user_id)
        if not removed:
            await edit_interaction(interaction, content="⚠️  You are not in this group.", view=view)
            return

        board_cog = interaction.client.cogs.get("BoardCog")
        if board_cog:
            await board_cog.schedule_board_update()

        from .embeds import group_left_embed

        new = ResultView(self.db, self.config, view.state, view.owner_id, destination="mygroups")
        ok = await edit_interaction(
            interaction,
            content=None,
            embeds=[group_left_embed(self.group)],
            view=new,
        )
        if ok:
            _stop(view)


class EditButton(discord.ui.Button):
    def __init__(self, group: Group, db, config):
        super().__init__(label="Edit Group", style=discord.ButtonStyle.primary, emoji="✏️", row=0)
        self.group = group
        self.db = db
        self.config = config

    async def callback(self, interaction: discord.Interaction):
        from .modals import EditGroupModal

        view: GroupActionView = self.view
        try:
            await interaction.response.send_modal(
                EditGroupModal(
                    group=self.group,
                    db=self.db,
                    config=self.config,
                    state=view.state,
                    owner_id=view.owner_id,
                    source_view=view,
                )
            )
        except discord.HTTPException as exc:
            logger.warning("Could not open the edit form: %s", exc)


class CancelButton(discord.ui.Button):
    def __init__(self, group: Group, db, config):
        super().__init__(label="Cancel Group", style=discord.ButtonStyle.danger, emoji="❌", row=0)
        self.group = group
        self.db = db
        self.config = config

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        is_owner = guild is not None and guild.owner_id == interaction.user.id
        is_creator = self.group.creator_discord_id == interaction.user.id

        if not is_creator and not is_owner:
            try:
                await interaction.response.send_message(
                    "❌  Only the group creator or the server owner can cancel a group.",
                    ephemeral=True,
                )
            except discord.HTTPException as exc:
                logger.warning("Could not send the cancel warning: %s", exc)
            return

        from .modals import CancelGroupModal

        view: GroupActionView = self.view
        try:
            await interaction.response.send_modal(
                CancelGroupModal(
                    group=self.group,
                    db=self.db,
                    config=self.config,
                    state=view.state,
                    owner_id=view.owner_id,
                    source_view=view,
                )
            )
        except discord.HTTPException as exc:
            logger.warning("Could not open the cancel form: %s", exc)


class GroupActionView(PrivateView):
    """
    Leave / Edit / Cancel for one group.
    Edit and Cancel are only shown to the group creator or server owner.
    Back returns to My Group without posting another message.
    """

    def __init__(
        self,
        group: Group,
        user_id: int,
        is_creator: bool,
        is_owner: bool,
        db,
        config,
        state: DashboardState,
    ):
        super().__init__(user_id)
        self.group = group
        self.db = db
        self.config = config
        self.state = state
        self.add_item(LeaveButton(group, user_id, db, config, is_creator))
        if is_creator or is_owner:
            self.add_item(EditButton(group, db, config))
            self.add_item(CancelButton(group, db, config))
        self.add_item(BackButton(destination="mygroups", row=1))


# ── Public events board ──────────────────────────────────────────────────────

class _PublicPageButton(discord.ui.Button):
    def __init__(self, direction: int, disabled: bool):
        custom_id = "gf:board:prev" if direction < 0 else "gf:board:next"
        super().__init__(
            label="Previous" if direction < 0 else "Next",
            style=discord.ButtonStyle.secondary,
            emoji="◀" if direction < 0 else "▶",
            custom_id=custom_id,
            disabled=disabled,
            row=0,
        )
        self.direction = direction

    async def callback(self, interaction: discord.Interaction):
        board = interaction.client.cogs.get("BoardCog")
        if board is None:
            try:
                await interaction.response.send_message(
                    "The events board is unavailable right now.",
                    ephemeral=True,
                )
            except discord.HTTPException as exc:
                logger.warning("Could not report a missing board: %s", exc)
            return
        await board.turn_page(interaction, self.direction)


class PublicBoardView(discord.ui.View):
    """
    Persistent Previous / Next controls for the public board.

    There is no category filter here. ``listener=True`` registers a process-wide
    handler so the buttons still work after a restart.
    """

    def __init__(self, page: int = 0, total_pages: int = 1, *, listener: bool = False):
        super().__init__(timeout=None)
        previous_disabled = False if listener else page <= 0
        next_disabled = False if listener else page >= total_pages - 1
        self.add_item(_PublicPageButton(-1, previous_disabled))
        self.add_item(_PublicPageButton(1, next_disabled))
