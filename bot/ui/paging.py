"""Shared event ordering and pagination for the public board and the private dashboard.

Both surfaces show the same groups. The public board never filters by category;
the private dashboard passes a category when the user picks one.
"""

from typing import Optional, Sequence, Tuple

PAGE_SIZE = 3
ALL_EVENTS = "ALL"


def paginate_groups(
    groups: Sequence,
    page: int,
    category: Optional[str] = None,
    page_size: int = PAGE_SIZE,
) -> Tuple[list, int, int, int]:
    """Return (page_groups, page, total_pages, total).

    Groups are ordered by start time, earliest first. ``page`` is clamped so a
    stale page index still lands on a real page after events change.
    """
    ordered = sorted(groups, key=lambda group: (group.event_datetime_utc, group.id))
    if category:
        ordered = [group for group in ordered if group.category == category]

    total = len(ordered)
    if total == 0:
        return [], 0, 1, 0

    total_pages = (total + page_size - 1) // page_size
    if page < 0:
        page = 0
    if page >= total_pages:
        page = total_pages - 1

    start = page * page_size
    return ordered[start:start + page_size], page, total_pages, total


class DashboardState:
    """Page and category for one user's private Group Finder dashboard."""

    def __init__(self):
        self.page = 0
        self.category: Optional[str] = None

    def set_category(self, value: str) -> None:
        category = None if value == ALL_EVENTS else value
        if category != self.category:
            self.page = 0
        self.category = category

    def shift_page(self, delta: int) -> None:
        self.page = max(0, self.page + delta)
