"""Pagination, board embeds, and dashboard controls."""

import asyncio
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands

from bot.models import CATEGORIES, Group, GroupStatus
from bot.ui.embeds import build_board_embeds
from bot.ui.paging import PAGE_SIZE, DashboardState, paginate_groups
from bot.ui.views import (
    CategorySelectView,
    GroupActionView,
    GroupFinderHubView,
    JoinView,
    MyGroupsView,
    PublicBoardView,
    filter_joinable,
)


def _group(gid, title, category, hours, status=GroupStatus.OPEN):
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    return Group(
        id=gid,
        creator_discord_id=10,
        title=title,
        category=category,
        description="Meet at the guild hall.",
        location="Kamadan",
        event_datetime_utc=now + timedelta(hours=hours),
        minimum_players=4,
        maximum_players=8,
        status=status,
        cancellation_reason=None,
        created_at=now,
        updated_at=now,
        member_count=4,
    )


def _events():
    # Inserted out of order on purpose. Earliest start time must come first.
    return [
        _group(7, "Festival Token Run", "General", 50),
        _group(2, "Underworld Clear", "Dungeons", 4),
        _group(5, "Hero Battles", "PvP", 20),
        _group(1, "Jade Quarry Farm", "Farming", 1),
        _group(4, "Nightfall Missions", "Missions", 12),
        _group(6, "Alliance Battles", "PvP", 28),
        _group(3, "Domain of Anguish", "PvE", 8),
        _group(8, "Random Arena", "PvP", 36),
    ]


class FakeDB:
    def __init__(self, groups):
        self.groups = groups

    async def get_active_groups(self):
        return list(self.groups)


def test_page_size_is_three():
    assert PAGE_SIZE == 3


def test_events_are_ordered_earliest_first_and_paged():
    page0, page, pages, total = paginate_groups(_events(), 0)
    assert (page, pages, total) == (0, 3, 8)
    assert [group.title for group in page0] == [
        "Jade Quarry Farm",
        "Underworld Clear",
        "Domain of Anguish",
    ]

    page1, page, pages, total = paginate_groups(_events(), 1)
    assert page == 1
    assert [group.title for group in page1] == [
        "Nightfall Missions",
        "Hero Battles",
        "Alliance Battles",
    ]

    page2, page, _, _ = paginate_groups(_events(), 2)
    assert page == 2
    assert [group.title for group in page2] == ["Random Arena", "Festival Token Run"]


def test_stale_page_is_clamped_when_events_change():
    rendered = build_board_embeds(_events(), page=99)
    assert rendered.page == 2
    assert rendered.total_pages == 3
    assert "Random Arena" in rendered.embeds[0].description
    assert "Jade Quarry Farm" not in rendered.embeds[0].description


def test_same_start_time_is_stable_by_id():
    now = datetime(2026, 12, 8, 18, 0, tzinfo=timezone.utc)
    first = _group(4, "Later Id", "PvE", 1)
    second = _group(2, "Earlier Id", "PvP", 1)
    first.event_datetime_utc = now
    second.event_datetime_utc = now
    shown, _, _, _ = paginate_groups([first, second], 0)
    assert [group.title for group in shown] == ["Earlier Id", "Later Id"]


def test_public_board_has_every_category_and_no_filter_label():
    rendered = build_board_embeds(_events(), page=0)
    description = rendered.embeds[0].description
    footer = rendered.embeds[0].footer.text
    assert description.startswith("**8 active groups**")
    assert "Showing 1–3 of 8." in description
    assert footer == "Page 1 of 3 · Last updated"
    assert "PvE" not in footer
    assert "Farming" not in footer
    assert rendered.embeds[0].author.name == "Group Finder"


def test_public_second_page_is_the_next_three():
    rendered = build_board_embeds(_events(), page=1)
    description = rendered.embeds[0].description
    assert "Showing 4–6 of 8." in description
    assert rendered.embeds[0].footer.text == "Page 2 of 3 · Last updated"
    assert "Nightfall Missions" in description
    assert "Jade Quarry Farm" not in description


def test_category_filter_keeps_chronological_order_and_resets_via_state():
    state = DashboardState()
    state.page = 2
    state.set_category("PvP")
    assert state.page == 0
    assert state.category == "PvP"

    rendered = build_board_embeds(_events(), page=state.page, category=state.category)
    assert [title for title in (
        "Hero Battles",
        "Alliance Battles",
        "Random Arena",
    ) if title in rendered.embeds[0].description] == [
        "Hero Battles",
        "Alliance Battles",
        "Random Arena",
    ]
    assert "Jade Quarry Farm" not in rendered.embeds[0].description
    assert "Domain of Anguish" not in rendered.embeds[0].description
    assert rendered.total == 3
    assert rendered.embeds[0].footer.text == "Page 1 of 1 · PvP · Last updated"
    assert rendered.embeds[0].description.startswith("**3 PvP groups**")

    # Selecting the current category again keeps the page.
    state.page = 1
    state.set_category("PvP")
    assert state.page == 1

    state.set_category("ALL")
    assert state.category is None
    assert state.page == 0


def test_filtered_results_page_and_empty_category():
    extra = _events() + [_group(9, "GvG Scrim", "PvP", 40)]
    first, page, pages, total = paginate_groups(extra, 0, "PvP")
    assert (page, pages, total) == (0, 2, 4)
    assert [group.title for group in first] == [
        "Hero Battles",
        "Alliance Battles",
        "Random Arena",
    ]
    second, page, _, _ = paginate_groups(extra, 1, "PvP")
    assert page == 1
    assert [group.title for group in second] == ["GvG Scrim"]

    rendered = build_board_embeds(extra, page=0, category="Missions")
    assert rendered.total == 1
    assert "Nightfall Missions" in rendered.embeds[0].description

    empty = build_board_embeds([_group(1, "Jade Quarry Farm", "Farming", 1)], category="Dungeons")
    assert empty.total == 0
    assert empty.page == 0
    assert "No upcoming Dungeons events." in empty.embeds[0].description


def test_empty_public_board_keeps_the_existing_empty_state():
    rendered = build_board_embeds([])
    assert rendered.total_pages == 1
    assert "No active groups right now." in rendered.embeds[0].description
    assert rendered.embeds[0].footer.text == "Use /findgroup to get started"


def test_exactly_three_events_are_one_page():
    groups = _events()[:3]
    shown, page, pages, total = paginate_groups(groups, 0)
    assert (page, pages, total) == (0, 1, 3)
    assert len(shown) == 3


def test_public_controls_have_no_category_filter():
    first = PublicBoardView(page=0, total_pages=3)
    assert first.is_persistent()
    assert [item.label for item in first.children] == ["Previous", "Next"]
    assert first.children[0].disabled
    assert not first.children[1].disabled
    assert first.children[0].custom_id == "gf:board:prev"
    assert first.children[1].custom_id == "gf:board:next"
    assert not any(isinstance(item, discord.ui.Select) for item in first.children)

    last = PublicBoardView(page=2, total_pages=3)
    assert not last.children[0].disabled
    assert last.children[1].disabled

    only = PublicBoardView(page=0, total_pages=1)
    assert all(item.disabled for item in only.children)

    listener = PublicBoardView(listener=True)
    assert listener.is_persistent()
    assert all(not item.disabled for item in listener.children)

    bot = commands.Bot(command_prefix="!", intents=discord.Intents.default())
    bot.add_view(listener)


def test_private_dashboard_home_screen():
    state = DashboardState()
    view = asyncio.run(GroupFinderHubView.create(FakeDB(_events()), None, state, owner_id=42))
    labels = [item.label for item in view.children if isinstance(item, discord.ui.Button)]
    assert labels == ["Create Group", "Join Group", "My Group", "Previous", "Next"]
    previous = next(item for item in view.children if getattr(item, "label", None) == "Previous")
    nxt = next(item for item in view.children if getattr(item, "label", None) == "Next")
    assert previous.disabled
    assert not nxt.disabled

    select = next(item for item in view.children if isinstance(item, discord.ui.Select))
    assert [option.label for option in select.options] == ["All Events", *CATEGORIES]
    assert "Community" not in [option.label for option in select.options]
    assert select.options[0].default is True
    assert "Jade Quarry Farm" in view.embeds[0].description
    assert "Random Arena" not in view.embeds[0].description
    # The private home board uses the same unfiltered chronological embed.
    assert view.embeds[0].footer.text == "Page 1 of 3 · Last updated"
    view.to_components()


def test_private_dashboard_category_resets_to_first_page():
    state = DashboardState()
    state.page = 2
    state.set_category("PvP")
    view = asyncio.run(
        GroupFinderHubView.create(FakeDB(_events()), None, state, owner_id=7)
    )
    assert state.page == 0
    select = next(item for item in view.children if isinstance(item, discord.ui.Select))
    chosen = [option.label for option in select.options if option.default]
    assert chosen == ["PvP"]
    assert view.embeds[0].footer.text == "Page 1 of 1 · PvP · Last updated"
    assert next(item for item in view.children if getattr(item, "label", None) == "Previous").disabled
    assert next(item for item in view.children if getattr(item, "label", None) == "Next").disabled


def test_join_and_my_group_screens_have_back_to_the_dashboard():
    state = DashboardState()
    state.page = 1
    state.category = "PvE"

    empty_join = JoinView([], None, None, state, owner_id=5)
    assert [item.label for item in empty_join.children] == ["Back"]
    assert empty_join.children[0].destination == "home"
    assert empty_join.state.category == "PvE"

    groups = _events()
    join = JoinView(groups, None, None, state, owner_id=5)
    assert join.children[0].placeholder.startswith("Choose a group")
    assert join.children[1].label == "Back"
    assert join.children[1].destination == "home"

    mine = MyGroupsView(groups[:1], user_id=10, db=None, config=None, state=state)
    assert mine.children[1].label == "Back"
    assert mine.children[1].destination == "home"

    empty_mine = MyGroupsView([], user_id=10, db=None, config=None, state=state)
    assert [item.label for item in empty_mine.children] == ["Back"]

    create = CategorySelectView(None, None, state, owner_id=5)
    assert create.children[1].label == "Back"
    assert [option.label for option in create.children[0].options] == CATEGORIES

    detail = GroupActionView(
        groups[0],
        user_id=10,
        is_creator=True,
        is_owner=False,
        db=None,
        config=None,
        state=state,
    )
    back = next(item for item in detail.children if item.label == "Back")
    assert back.destination == "mygroups"
    assert [item.label for item in detail.children] == [
        "Disband Group",
        "Edit Group",
        "Cancel Group",
        "Back",
    ]


def test_joinable_groups_skip_full_started_and_joined():
    groups = [
        _group(1, "Open", "PvE", 1, GroupStatus.OPEN),
        _group(2, "Full", "PvP", 2, GroupStatus.FULL),
        _group(3, "Started", "Dungeons", 3, GroupStatus.STARTED),
        _group(4, "Ready", "Farming", 4, GroupStatus.READY),
    ]
    joinable = filter_joinable(groups, [groups[0]])
    assert [group.title for group in joinable] == ["Ready"]
