"""Embed builders for the Group Finder board and its notifications."""

import discord
from datetime import datetime, timezone
from typing import List, NamedTuple, Optional

from ..models import Group, GroupStatus
from .paging import PAGE_SIZE, paginate_groups

# ── Colours ──────────────────────────────────────────────────────────────────

ACCENT = 0x5865F2   # Header
SUCCESS = 0x57F287
WARNING = 0xFEE75C
DANGER = 0xED4245
NEUTRAL = 0x99AAB5

CATEGORY_COLORS = {
    "PvE":      0x57F287,
    "PvP":      0xED4245,
    "Farming":  0xFEE75C,
    "Missions": 0x5865F2,
    "Dungeons": 0xEB459E,
    "General":  0x99AAB5,
}

CATEGORY_EMOJI = {
    "PvE":      "⚔️",
    "PvP":      "🗡️",
    "Farming":  "🌾",
    "Missions": "📜",
    "Dungeons": "🏰",
    "General":  "🎮",
}

STATUS_EMOJI = {
    GroupStatus.OPEN:      "🟢",
    GroupStatus.FULL:      "🔴",
    GroupStatus.READY:     "🟡",
    GroupStatus.STARTED:   "🔵",
    GroupStatus.COMPLETED: "✅",
    GroupStatus.CANCELLED: "❌",
    GroupStatus.EXPIRED:   "⏰",
}

STATUS_LABEL = {
    GroupStatus.OPEN:      "Available",
    GroupStatus.FULL:      "Full",
    GroupStatus.READY:     "Ready to go",
    GroupStatus.STARTED:   "In progress",
    GroupStatus.COMPLETED: "Completed",
    GroupStatus.CANCELLED: "Cancelled",
    GroupStatus.EXPIRED:   "Expired",
}

# One embed holds every group. Discord caps a description at 4096 characters.
_MAX_DESCRIPTION = 4096
_RULE = "─" * 24


def _fmt_dt(dt: datetime) -> str:
    return dt.strftime("%d %b %Y · %H:%M UTC")


def _fmt_dt_short(dt: datetime) -> str:
    return dt.strftime("%d %b · %H:%M UTC")


def _players_short(group: Group) -> str:
    if group.maximum_players:
        count = f"{group.member_count}/{group.maximum_players} joined"
    else:
        count = f"{group.member_count} joined"
    line = f"{count} · Min {group.minimum_players}"
    if group.member_count < group.minimum_players:
        needed = group.minimum_players - group.member_count
        line += f" · {needed} more needed"
    return line


def _group_block(group: Group) -> str:
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    st_emoji = STATUS_EMOJI.get(group.status, "❓")
    st_label = STATUS_LABEL.get(group.status, group.status.value)
    lines = [
        f"# {cat_emoji}  {group.title}",
        f"**When**\n{_fmt_dt_short(group.event_datetime_utc)}",
        f"**Players**\n{_players_short(group)}",
    ]
    if group.description:
        lines.append(f"**Details**\n{group.description}")
    if group.location:
        lines.append(f"**Notes**\n{group.location}")
    lines.append(f"**Status**\n{st_emoji} {st_label}\n")
    return "\n".join(lines)


# ── Board embed builders ──────────────────────────────────────────────────────

class BoardRender(NamedTuple):
    embeds: List[discord.Embed]
    page: int
    total_pages: int
    total: int


def build_board_embeds(
    groups: List[Group],
    icon_url: Optional[str] = None,
    *,
    page: int = 0,
    category: Optional[str] = None,
) -> BoardRender:
    """Build one page of the events board.

    ``category`` is only set by the private dashboard. Leave it empty for the
    public board so every category stays on the same chronological list.
    """
    shown, page, total_pages, total = paginate_groups(groups, page, category)
    now_ts = datetime.now(timezone.utc)

    if total == 0:
        if category:
            description = (
                f"**No upcoming {category} events.**\n\n"
                "Choose another category, or check back when a new group is created."
            )
            footer = f"No {category} events"
        else:
            description = (
                "**No active groups right now.**\n\n"
                "Use `/findgroup` to create one and recruit members for your activity.\n"
                "Groups will appear here automatically once created."
            )
            footer = "Use /findgroup to get started"
        embed = discord.Embed(description=description, color=ACCENT, timestamp=now_ts)
        embed.set_author(name="Group Finder", icon_url=icon_url)
        embed.set_footer(text=footer)
        return BoardRender([embed], page, total_pages, total)

    noun = "group" if total == 1 else "groups"
    if category:
        count_line = f"**{total} {category} {noun}**"
    else:
        count_line = f"**{total} active {noun}**"

    blocks = []
    for group in shown:
        block = _group_block(group)
        candidate = count_line + "\n\n" + f"\n{_RULE}\n\n".join([*blocks, block])
        if len(candidate) > _MAX_DESCRIPTION - 80:
            break
        blocks.append(block)

    if total_pages > 1 and blocks:
        start = page * PAGE_SIZE + 1
        end = start + len(blocks) - 1
        count_line += f"\nShowing {start}–{end} of {total}."

    embed = discord.Embed(
        description=count_line + "\n\n" + f"\n{_RULE}\n\n".join(blocks),
        color=ACCENT,
        timestamp=now_ts,
    )
    embed.set_author(name="Group Finder", icon_url=icon_url)
    if category:
        footer = f"Page {page + 1} of {total_pages} · {category} · Last updated"
    else:
        footer = f"Page {page + 1} of {total_pages} · Last updated"
    embed.set_footer(text=footer)
    return BoardRender([embed], page, total_pages, total)


# ── Confirmation / notification embeds ───────────────────────────────────────

def group_created_embed(group: Group) -> discord.Embed:
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    embed = discord.Embed(
        title="✅  Group Created",
        description=f"**{group.title}** has been added to the Group Finder board.",
        color=SUCCESS,
    )
    embed.add_field(name="Activity", value=f"{cat_emoji} {group.category}", inline=True)
    embed.add_field(name="Time", value=_fmt_dt(group.event_datetime_utc), inline=True)
    embed.add_field(
        name="Attendance",
        value=f"Min: {group.minimum_players}"
              + (f"  ·  Max: {group.maximum_players}" if group.maximum_players else ""),
        inline=False,
    )
    if group.description:
        embed.add_field(name="Description", value=group.description, inline=False)
    if group.location:
        embed.add_field(name="Location / Notes", value=group.location, inline=False)
    embed.set_footer(text=f"Group ID: {group.id}")
    return embed


def group_joined_embed(group: Group) -> discord.Embed:
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    embed = discord.Embed(
        title="✅  Joined Group",
        description=f"You have joined **{group.title}**.",
        color=SUCCESS,
    )
    embed.add_field(name="Activity", value=f"{cat_emoji} {group.category}", inline=True)
    embed.add_field(name="Time", value=_fmt_dt(group.event_datetime_utc), inline=True)
    embed.add_field(name="Players", value=f"{group.member_count + 1}", inline=True)
    embed.set_footer(text="You will receive a reminder 15 minutes before the event starts.")
    return embed


def group_left_embed(group: Group) -> discord.Embed:
    return discord.Embed(
        title="👋  Left Group",
        description=f"You have left **{group.title}**.",
        color=NEUTRAL,
    )


def reminder_embed(group: Group) -> discord.Embed:
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    embed = discord.Embed(
        title="⏰  Group Starting Soon",
        description=(
            f"**{group.title}** is starting in approximately 15 minutes!"
        ),
        color=WARNING,
    )
    embed.add_field(name="Activity", value=f"{cat_emoji} {group.category}", inline=True)
    embed.add_field(name="Start Time", value=_fmt_dt(group.event_datetime_utc), inline=True)
    embed.add_field(name="Players Signed Up", value=str(group.member_count), inline=True)
    if group.description:
        embed.add_field(name="Details", value=group.description, inline=False)
    if group.location:
        embed.add_field(name="Location / Notes", value=group.location, inline=False)
    embed.set_footer(text="Good luck and have fun!")
    return embed


def cancellation_embed(group: Group, reason: str) -> discord.Embed:
    embed = discord.Embed(
        title="❌  Group Cancelled",
        description=f"**{group.title}** has been cancelled.",
        color=DANGER,
    )
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.add_field(
        name="Was scheduled for",
        value=_fmt_dt(group.event_datetime_utc),
        inline=False,
    )
    return embed


def mygroups_embed(groups: List[Group], username: str) -> discord.Embed:
    if not groups:
        return discord.Embed(
            title="📂  My Groups",
            description="You are not currently in any active groups.\nUse `/findgroup` to create one or `/joingroup` to join one.",
            color=NEUTRAL,
        )

    embed = discord.Embed(
        title="📂  My Groups",
        description=f"**{len(groups)} active {'group' if len(groups) == 1 else 'groups'}** for {username}",
        color=ACCENT,
    )
    for group in groups:
        cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
        st_emoji = STATUS_EMOJI.get(group.status, "❓")
        st_label = STATUS_LABEL.get(group.status, group.status.value)
        if group.maximum_players:
            players = f"{group.member_count}/{group.maximum_players}"
        else:
            players = str(group.member_count)
        embed.add_field(
            name=f"{cat_emoji} {group.title}  (ID: {group.id})",
            value=(
                f"🕐 {_fmt_dt_short(group.event_datetime_utc)}\n"
                f"👥 {players} players  ·  {st_emoji} {st_label}"
            ),
            inline=False,
        )
    embed.set_footer(text="Select a group below to manage it.")
    return embed


def group_detail_embed(group: Group, members: list) -> discord.Embed:
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    st_emoji = STATUS_EMOJI.get(group.status, "❓")
    st_label = STATUS_LABEL.get(group.status, group.status.value)

    if group.maximum_players:
        players = f"{group.member_count}/{group.maximum_players}"
    else:
        players = str(group.member_count)

    embed = discord.Embed(
        title=f"{cat_emoji}  {group.title}",
        color=CATEGORY_COLORS.get(group.category, ACCENT),
    )
    embed.add_field(name="Activity", value=group.category, inline=True)
    embed.add_field(name="Status", value=f"{st_emoji} {st_label}", inline=True)
    embed.add_field(name="Time", value=_fmt_dt(group.event_datetime_utc), inline=False)
    embed.add_field(
        name="Players",
        value=f"{players}  ·  Min: {group.minimum_players}",
        inline=True,
    )
    embed.add_field(name="Creator", value=f"<@{group.creator_discord_id}>", inline=True)
    if group.description:
        embed.add_field(name="Description", value=group.description, inline=False)
    if group.location:
        embed.add_field(name="Location / Notes", value=group.location, inline=False)

    if members:
        member_list = "  ".join(f"<@{m}>" for m in members[:20])
        if len(members) > 20:
            member_list += f"  *…and {len(members) - 20} more*"
        embed.add_field(name="Roster", value=member_list, inline=False)

    embed.set_footer(text=f"Group ID: {group.id}  ·  Created {group.created_at.strftime('%d %b %Y')}")
    return embed
