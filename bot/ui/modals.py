"""Discord modal dialogs for group creation and editing."""

import discord
import logging
import re
from datetime import datetime, timezone
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


def parse_datetime_utc(value: str) -> Optional[datetime]:
    """
    Accept HH:MM DD-MM in 24-hour UTC, for example 20:00 15-01.
    The year is this UTC year when that moment is still ahead, otherwise next year.
    Returns a timezone-aware UTC datetime, or None when the text or the day is invalid.
    A valid day that is not in the future is still returned so the caller can reject it.
    """
    match = re.fullmatch(r"(\d{1,2}):(\d{2})\s+(\d{1,2})-(\d{1,2})", value.strip())
    if not match:
        return None
    hour, minute, day, month = (int(part) for part in match.groups())
    if hour > 23 or minute > 59 or not 1 <= month <= 12 or not 1 <= day <= 31:
        return None

    now = datetime.now(timezone.utc)
    parsed = None
    for year in (now.year, now.year + 1):
        try:
            dt = datetime(year, month, day, hour, minute, tzinfo=timezone.utc)
        except ValueError:
            continue
        if dt > now:
            return dt
        parsed = dt
    return parsed


def parse_players(value: str) -> Tuple[Optional[int], Optional[int]]:
    """
    Parse "4" → (4, None) or "4/8" → (4, 8).
    Returns (None, None) on parse failure.
    """
    value = value.strip()
    try:
        if "/" in value:
            parts = value.split("/", 1)
            return int(parts[0].strip()), int(parts[1].strip())
        return int(value), None
    except (ValueError, IndexError):
        return None, None


async def _defer_modal(interaction: discord.Interaction) -> bool:
    """Acknowledge a modal submit so the original message can be edited."""
    if interaction.response.is_done():
        return True
    try:
        await interaction.response.defer()
        return True
    except discord.HTTPException as exc:
        logger.warning("Could not acknowledge modal submit: %s", exc)
        return False


def _modal_context(modal, interaction: discord.Interaction):
    from .paging import DashboardState

    state = modal.state or DashboardState()
    owner_id = modal.owner_id or interaction.user.id
    return state, owner_id


async def _report_modal_error(interaction: discord.Interaction, content: str) -> None:
    try:
        if interaction.response.is_done():
            await interaction.followup.send(content, ephemeral=True)
        else:
            await interaction.response.send_message(content, ephemeral=True)
    except discord.HTTPException:
        logger.warning("Could not report a modal error to the user.")


async def _show_modal_result(modal, interaction: discord.Interaction, **kwargs) -> bool:
    from .views import _stop, edit_or_followup

    ok = await edit_or_followup(interaction, **kwargs)
    if ok:
        _stop(getattr(modal, "source_view", None))
    return ok


class CreateGroupModal(discord.ui.Modal):
    """Five-field modal for creating a group. Category is set before opening."""

    def __init__(self, category: str, db, config, state=None, owner_id=None, source_view=None):
        super().__init__(title=f"Create {category} Group", timeout=300)
        self.category = category
        self.db = db
        self.config = config
        self.state = state
        self.owner_id = owner_id
        self.source_view = source_view

        self.title_input = discord.ui.TextInput(
            label="Group Title",
            placeholder="e.g. Jade Quarry Daily Farm",
            max_length=100,
            required=True,
        )
        self.datetime_input = discord.ui.TextInput(
            label="Time & Date (UTC)",
            placeholder="HH:MM DD-MM  e.g. 20:00 15-01",
            max_length=14,
            required=True,
        )
        self.players_input = discord.ui.TextInput(
            label="Min / Max Players  (e.g. 4  or  4/8)",
            placeholder="4  or  4/8",
            max_length=10,
            required=True,
        )
        self.description_input = discord.ui.TextInput(
            label="Description",
            style=discord.TextStyle.paragraph,
            placeholder="Brief description of the activity…",
            max_length=500,
            required=True,
        )
        self.location_input = discord.ui.TextInput(
            label="Location / Notes  (optional)",
            placeholder="e.g. World 1 — bring your best gear",
            max_length=200,
            required=False,
        )

        self.add_item(self.title_input)
        self.add_item(self.datetime_input)
        self.add_item(self.players_input)
        self.add_item(self.description_input)
        self.add_item(self.location_input)

    async def on_submit(self, interaction: discord.Interaction):
        if not await _defer_modal(interaction):
            return

        # ── Validate date/time ──
        event_dt = parse_datetime_utc(self.datetime_input.value)
        if not event_dt:
            await self._show_form_error(
                interaction,
                "❌  Invalid date/time. Use `HH:MM DD-MM` (24-hour UTC), for example `20:00 15-01`.",
            )
            return

        if event_dt <= datetime.now(timezone.utc):
            await self._show_form_error(
                interaction,
                "❌  The event time must be in the future.",
            )
            return

        # ── Validate players ──
        min_p, max_p = parse_players(self.players_input.value)
        if min_p is None:
            await self._show_form_error(
                interaction,
                "❌  Invalid player count. Use `4` for minimum only, or `4/8` for min/max.",
            )
            return

        if min_p < 1:
            await self._show_form_error(
                interaction,
                "❌  Minimum players must be at least 1.",
            )
            return

        if max_p is not None and max_p < min_p:
            await self._show_form_error(
                interaction,
                "❌  Maximum players cannot be less than minimum players.",
            )
            return

        # ── Create group ──
        try:
            group_id = await self.db.create_group(
                creator_id=interaction.user.id,
                title=self.title_input.value.strip(),
                category=self.category,
                description=self.description_input.value.strip(),
                location=self.location_input.value.strip() or None,
                event_dt=event_dt,
                min_players=min_p,
                max_players=max_p,
            )
            # Creator auto-joins
            await self.db.add_member(group_id, interaction.user.id)

            group = await self.db.get_group(group_id)
        except Exception as exc:
            logger.exception("Error creating group")
            await self._show_form_error(
                interaction,
                f"❌  An error occurred while creating the group: {exc}",
            )
            return

        # ── Notify board cog ──
        board_cog = interaction.client.cogs.get("BoardCog")
        if board_cog:
            await board_cog.schedule_board_update()

        from .embeds import group_created_embed
        from .views import ResultView

        state, owner_id = _modal_context(self, interaction)
        view = ResultView(self.db, self.config, state, owner_id, destination="home")
        await _show_modal_result(
            self,
            interaction,
            content=None,
            embeds=[group_created_embed(group)],
            view=view,
        )

    async def _show_form_error(self, interaction: discord.Interaction, content: str):
        from .views import CategorySelectView

        state, owner_id = _modal_context(self, interaction)
        view = CategorySelectView(self.db, self.config, state, owner_id)
        await _show_modal_result(self, interaction, content=content, embeds=[], view=view)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        logger.exception("Modal error in CreateGroupModal")
        await _report_modal_error(interaction, "❌  Something went wrong. Please try again.")


class EditGroupModal(discord.ui.Modal):
    """Modal for editing an existing group's details."""

    def __init__(self, group, db, config, state=None, owner_id=None, source_view=None):
        super().__init__(title=f"Edit: {group.title[:40]}", timeout=300)
        self.group = group
        self.db = db
        self.config = config
        self.state = state
        self.owner_id = owner_id
        self.source_view = source_view

        self.title_input = discord.ui.TextInput(
            label="Group Title",
            default=group.title,
            max_length=100,
            required=True,
        )
        self.datetime_input = discord.ui.TextInput(
            label="Time & Date (UTC)",
            placeholder="HH:MM DD-MM  e.g. 20:00 15-01",
            default=group.event_datetime_utc.strftime("%H:%M %d-%m"),
            max_length=14,
            required=True,
        )
        self.players_input = discord.ui.TextInput(
            label="Min / Max Players",
            default=(
                f"{group.minimum_players}/{group.maximum_players}"
                if group.maximum_players
                else str(group.minimum_players)
            ),
            max_length=10,
            required=True,
        )
        self.description_input = discord.ui.TextInput(
            label="Description",
            style=discord.TextStyle.paragraph,
            default=group.description,
            max_length=500,
            required=True,
        )
        self.location_input = discord.ui.TextInput(
            label="Location / Notes  (optional)",
            default=group.location or "",
            max_length=200,
            required=False,
        )

        self.add_item(self.title_input)
        self.add_item(self.datetime_input)
        self.add_item(self.players_input)
        self.add_item(self.description_input)
        self.add_item(self.location_input)

    async def on_submit(self, interaction: discord.Interaction):
        if not await _defer_modal(interaction):
            return

        event_dt = parse_datetime_utc(self.datetime_input.value)
        if not event_dt:
            await self._show_back(
                interaction,
                "❌  Invalid date/time. Use `HH:MM DD-MM` (24-hour UTC), for example `20:00 15-01`.",
            )
            return

        if event_dt <= datetime.now(timezone.utc):
            await self._show_back(interaction, "❌  The event time must be in the future.")
            return

        min_p, max_p = parse_players(self.players_input.value)
        if min_p is None:
            await self._show_back(interaction, "❌  Invalid player count format.")
            return

        if max_p is not None and max_p < min_p:
            await self._show_back(interaction, "❌  Maximum players cannot be less than minimum.")
            return

        try:
            await self.db.update_group(
                self.group.id,
                title=self.title_input.value.strip(),
                event_datetime_utc=event_dt.isoformat(),
                minimum_players=min_p,
                maximum_players=max_p,
                description=self.description_input.value.strip(),
                location=self.location_input.value.strip() or None,
            )
            # Reset any reminder_sent flags since the time changed
            if event_dt != self.group.event_datetime_utc:
                await self.db.conn.execute(
                    "UPDATE group_members SET reminder_sent = 0 WHERE group_id = ?",
                    (self.group.id,),
                )
                await self.db.conn.commit()
        except Exception as exc:
            logger.exception("Error editing group")
            await self._show_back(interaction, f"❌  Error updating group: {exc}")
            return

        board_cog = interaction.client.cogs.get("BoardCog")
        if board_cog:
            await board_cog.schedule_board_update()

        await self._show_back(
            interaction,
            f"✅  **{self.title_input.value.strip()}** has been updated.",
        )

    async def _show_back(self, interaction: discord.Interaction, content: str):
        from .views import ResultView

        state, owner_id = _modal_context(self, interaction)
        view = ResultView(self.db, self.config, state, owner_id, destination="mygroups")
        await _show_modal_result(self, interaction, content=content, embeds=[], view=view)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        logger.exception("Modal error in EditGroupModal")
        await _report_modal_error(interaction, "❌  Something went wrong. Please try again.")


class CancelGroupModal(discord.ui.Modal):
    """Single-field modal for capturing a cancellation reason."""

    def __init__(self, group, db, config, state=None, owner_id=None, source_view=None):
        super().__init__(title=f"Cancel: {group.title[:40]}", timeout=120)
        self.group = group
        self.db = db
        self.config = config
        self.state = state
        self.owner_id = owner_id
        self.source_view = source_view

        self.reason_input = discord.ui.TextInput(
            label="Cancellation Reason",
            style=discord.TextStyle.paragraph,
            placeholder="Why is this group being cancelled?",
            max_length=300,
            required=True,
        )
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction):
        if not await _defer_modal(interaction):
            return

        from ..models import GroupStatus
        reason = self.reason_input.value.strip()

        try:
            await self.db.set_group_status(self.group.id, GroupStatus.CANCELLED, reason)
        except Exception as exc:
            logger.exception("Error cancelling group")
            await self._show_back(interaction, f"❌  Error: {exc}")
            return

        # Notify all members
        from .embeds import cancellation_embed
        cancel_embed = cancellation_embed(self.group, reason)

        member_ids = await self.db.get_member_discord_ids(self.group.id)
        for uid in member_ids:
            if uid == interaction.user.id:
                continue
            try:
                user = await interaction.client.fetch_user(uid)
                await user.send(embed=cancel_embed)
            except Exception:
                pass

        board_cog = interaction.client.cogs.get("BoardCog")
        if board_cog:
            await board_cog.schedule_board_update()

        await self._show_back(
            interaction,
            f"✅  **{self.group.title}** has been cancelled. All members have been notified.",
        )

    async def _show_back(self, interaction: discord.Interaction, content: str):
        from .views import ResultView

        state, owner_id = _modal_context(self, interaction)
        view = ResultView(self.db, self.config, state, owner_id, destination="mygroups")
        await _show_modal_result(self, interaction, content=content, embeds=[], view=view)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        logger.exception("Modal error in CancelGroupModal")
        await _report_modal_error(interaction, "❌  Something went wrong.")
