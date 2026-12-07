"""
Embed builders for the Group Finder board.

Three visual design styles are implemented:
  "modern"   – Clean, minimal, Discord blurple accent
  "dark"     – Polished professional, gold/amber accents
  "colorful" – Contemporary gaming, vibrant per-category colours

The active design is selected via the BOARD_DESIGN environment variable.
"""

import discord
from datetime import datetime, timezone
from typing import List, Optional

from ..models import Group, GroupStatus

# ── Design palettes ──────────────────────────────────────────────────────────

DESIGNS = {
    "modern": {
        "header":  0x5865F2,  # Discord blurple
        "success": 0x57F287,  # Green
        "warning": 0xFEE75C,  # Yellow
        "danger":  0xED4245,  # Red
        "neutral": 0x99AAB5,  # Grey
    },
    "dark": {
        "header":  0xFFB703,  # Amber / gold
        "success": 0x00B4D8,  # Cyan
        "warning": 0xFFB703,  # Amber
        "danger":  0xE63946,  # Red
        "neutral": 0x4A4E69,  # Muted purple
    },
    "colorful": {
        "header":  0xFF6B6B,  # Coral
        "success": 0x06D6A0,  # Teal
        "warning": 0xFFD166,  # Yellow
        "danger":  0xEF476F,  # Pink
        "neutral": 0x118AB2,  # Blue
    },
}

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
    "PvP":      "🔴",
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
    GroupStatus.OPEN:      "Recruiting",
    GroupStatus.FULL:      "Full",
    GroupStatus.READY:     "Ready to go",
    GroupStatus.STARTED:   "In progress",
    GroupStatus.COMPLETED: "Completed",
    GroupStatus.CANCELLED: "Cancelled",
    GroupStatus.EXPIRED:   "Expired",
}

GROUPS_PER_EMBED = 5   # max groups displayed per embed
MAX_EMBEDS = 10        # Discord allows up to 10 embeds per message


def _palette(design: str) -> dict:
    return DESIGNS.get(design, DESIGNS["modern"])


def _fmt_dt(dt: datetime) -> str:
    return dt.strftime("%d %b %Y · %H:%M UTC")


def _fmt_dt_short(dt: datetime) -> str:
    return dt.strftime("%d %b · %H:%M UTC")


def _player_line(group: Group) -> str:
    if group.maximum_players:
        bar = f"{group.member_count}/{group.maximum_players}"
    else:
        bar = f"{group.member_count} joined"

    if group.member_count < group.minimum_players:
        needed = group.minimum_players - group.member_count
        bar += f"  *(need {needed} more to meet minimum)*"
    return bar


# ── Per-group field builder ───────────────────────────────────────────────────

def _group_field(group: Group, design: str) -> tuple[str, str]:
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    st_emoji  = STATUS_EMOJI.get(group.status, "❓")
    st_label  = STATUS_LABEL.get(group.status, group.status.value)

    desc = group.description
    if len(desc) > 90:
        desc = desc[:87] + "…"

    if design == "dark":
        name = f"◈  {group.title}"
        value = (
            f"`{cat_emoji} {group.category}`  ·  `🕐 {_fmt_dt_short(group.event_datetime_utc)}`\n"
            f"**Players:** {_player_line(group)}  ·  **Min:** {group.minimum_players}\n"
            f"**Status:** {st_emoji} {st_label}"
        )
        if desc:
            value += f"\n> {desc}"
    elif design == "colorful":
        name = f"{cat_emoji}  **{group.title}**"
        value = (
            f"🕐 `{_fmt_dt_short(group.event_datetime_utc)}`\n"
            f"👥 {_player_line(group)} · 🎯 min {group.minimum_players}\n"
            f"{st_emoji} **{st_label}**"
        )
        if desc:
            value += f"\n*{desc}*"
    else:  # modern (default)
        name = f"**{group.title}**"
        value = (
            f"{cat_emoji} **{group.category}**  ·  🕐 {_fmt_dt_short(group.event_datetime_utc)}\n"
            f"👥 **Players:** {_player_line(group)}  ·  **Min:** {group.minimum_players}\n"
            f"{st_emoji} **Status:** {st_label}"
        )
        if desc:
            value += f"\n*{desc}*"

    return name, value


# ── Board embed builders ──────────────────────────────────────────────────────

def build_board_embeds(
    groups: List[Group],
    design: str = "modern",
    icon_url: Optional[str] = None,
) -> List[discord.Embed]:
    palette = _palette(design)
    now_ts = datetime.now(timezone.utc)

    if not groups:
        embed = discord.Embed(
            description=(
                "**No active groups right now.**\n\n"
                "Use `/findgroup` to create one and recruit members for your activity.\n"
                "Groups will appear here automatically once created."
            ),
            color=palette["header"],
            timestamp=now_ts,
        )
        embed.set_author(name="📋  GROUP FINDER", icon_url=icon_url)
        embed.set_footer(text="Group Finder  ·  Use /findgroup to get started")
        return [embed]

    # Split groups into pages of GROUPS_PER_EMBED
    pages = [groups[i : i + GROUPS_PER_EMBED] for i in range(0, len(groups), GROUPS_PER_EMBED)]
    pages = pages[:MAX_EMBEDS]  # safety cap

    embeds: List[discord.Embed] = []
    total = len(groups)

    for page_idx, page_groups in enumerate(pages):
        desc = f"**{total} active {'group' if total == 1 else 'groups'}**" if page_idx == 0 else ""

        embed = discord.Embed(
            description=desc,
            color=palette["header"],
            timestamp=now_ts if page_idx == 0 else None,
        )

        author_name = "📋  GROUP FINDER" if page_idx == 0 else "📋  GROUP FINDER  (continued)"
        embed.set_author(name=author_name, icon_url=icon_url)

        for group in page_groups:
            field_name, field_value = _group_field(group, design)
            embed.add_field(name=field_name, value=field_value, inline=False)
            embed.add_field(name="\u200b", value="\u200b", inline=False)  # visual spacer

        if len(pages) > 1:
            embed.set_footer(
                text=f"Group Finder  ·  Page {page_idx + 1}/{len(pages)}  ·  Last updated"
            )
        else:
            embed.set_footer(text="Group Finder  ·  Last updated")

        embeds.append(embed)

    return embeds


# ── Confirmation / notification embeds ───────────────────────────────────────

def group_created_embed(group: Group, design: str = "modern") -> discord.Embed:
    palette = _palette(design)
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    embed = discord.Embed(
        title="✅  Group Created",
        description=f"**{group.title}** has been added to the Group Finder board.",
        color=palette["success"],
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


def group_joined_embed(group: Group, design: str = "modern") -> discord.Embed:
    palette = _palette(design)
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    embed = discord.Embed(
        title="✅  Joined Group",
        description=f"You have joined **{group.title}**.",
        color=palette["success"],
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
        color=0x99AAB5,
    )


def reminder_embed(group: Group, design: str = "modern") -> discord.Embed:
    palette = _palette(design)
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    embed = discord.Embed(
        title="⏰  Group Starting Soon",
        description=(
            f"**{group.title}** is starting in approximately 15 minutes!"
        ),
        color=palette["warning"],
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


def cancellation_embed(group: Group, reason: str, design: str = "modern") -> discord.Embed:
    palette = _palette(design)
    embed = discord.Embed(
        title="❌  Group Cancelled",
        description=f"**{group.title}** has been cancelled.",
        color=palette["danger"],
    )
    embed.add_field(name="Reason", value=reason, inline=False)
    embed.add_field(
        name="Was scheduled for",
        value=_fmt_dt(group.event_datetime_utc),
        inline=False,
    )
    return embed


def mygroups_embed(groups: List[Group], username: str, design: str = "modern") -> discord.Embed:
    palette = _palette(design)
    if not groups:
        return discord.Embed(
            title="📂  My Groups",
            description="You are not currently in any active groups.\nUse `/findgroup` to create one or `/joingroup` to join one.",
            color=palette["neutral"],
        )

    embed = discord.Embed(
        title="📂  My Groups",
        description=f"**{len(groups)} active {'group' if len(groups) == 1 else 'groups'}** for {username}",
        color=palette["header"],
    )
    for group in groups:
        cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
        st_emoji  = STATUS_EMOJI.get(group.status, "❓")
        st_label  = STATUS_LABEL.get(group.status, group.status.value)
        is_creator = ""  # caller marks this via title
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


def group_detail_embed(group: Group, members: list, design: str = "modern") -> discord.Embed:
    palette = _palette(design)
    cat_emoji = CATEGORY_EMOJI.get(group.category, "🎮")
    st_emoji  = STATUS_EMOJI.get(group.status, "❓")
    st_label  = STATUS_LABEL.get(group.status, group.status.value)

    if group.maximum_players:
        players = f"{group.member_count}/{group.maximum_players}"
    else:
        players = str(group.member_count)

    embed = discord.Embed(
        title=f"{cat_emoji}  {group.title}",
        color=CATEGORY_COLORS.get(group.category, palette["header"]),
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
