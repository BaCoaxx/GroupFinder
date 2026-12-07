from enum import Enum
from dataclasses import dataclass
from datetime import datetime
from typing import Optional


class GroupStatus(str, Enum):
    OPEN = "OPEN"
    FULL = "FULL"
    READY = "READY"
    STARTED = "STARTED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


ACTIVE_STATUSES = frozenset({
    GroupStatus.OPEN,
    GroupStatus.FULL,
    GroupStatus.READY,
    GroupStatus.STARTED,
})

CATEGORIES = ["PvE", "PvP", "Farming", "Missions", "Dungeons", "General"]


@dataclass
class Group:
    id: int
    creator_discord_id: int
    title: str
    category: str
    description: str
    location: Optional[str]
    event_datetime_utc: datetime
    minimum_players: int
    maximum_players: Optional[int]
    status: GroupStatus
    cancellation_reason: Optional[str]
    created_at: datetime
    updated_at: datetime
    member_count: int = 0

    @property
    def is_full(self) -> bool:
        return self.maximum_players is not None and self.member_count >= self.maximum_players

    @property
    def has_minimum(self) -> bool:
        return self.member_count >= self.minimum_players

    @property
    def spaces_left(self) -> Optional[int]:
        if self.maximum_players is None:
            return None
        return max(0, self.maximum_players - self.member_count)

    def compute_status(self) -> "GroupStatus":
        """Derive status from current member count. Only valid for pre-event states."""
        if self.maximum_players and self.member_count >= self.maximum_players:
            return GroupStatus.FULL
        if self.member_count >= self.minimum_players:
            return GroupStatus.READY
        return GroupStatus.OPEN


@dataclass
class GroupMember:
    id: int
    group_id: int
    discord_user_id: int
    joined_at: datetime
    attendance_confirmed: bool
    reminder_sent: bool
