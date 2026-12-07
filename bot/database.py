import aiosqlite
import asyncio
import logging
import os
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Tuple

from .models import Group, GroupMember, GroupStatus

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    creator_discord_id  INTEGER NOT NULL,
    title               TEXT    NOT NULL,
    category            TEXT    NOT NULL,
    description         TEXT    NOT NULL DEFAULT '',
    location            TEXT,
    event_datetime_utc  TEXT    NOT NULL,
    minimum_players     INTEGER NOT NULL DEFAULT 2,
    maximum_players     INTEGER,
    status              TEXT    NOT NULL DEFAULT 'OPEN',
    cancellation_reason TEXT,
    created_at          TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS group_members (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id             INTEGER NOT NULL,
    discord_user_id      INTEGER NOT NULL,
    joined_at            TEXT    NOT NULL,
    attendance_confirmed INTEGER NOT NULL DEFAULT 0,
    reminder_sent        INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (group_id) REFERENCES groups(id),
    UNIQUE (group_id, discord_user_id)
);

CREATE TABLE IF NOT EXISTS bot_config (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS board_messages (
    channel_id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_groups_status   ON groups(status);
CREATE INDEX IF NOT EXISTS idx_groups_datetime ON groups(event_datetime_utc);
CREATE INDEX IF NOT EXISTS idx_members_group   ON group_members(group_id);
CREATE INDEX IF NOT EXISTS idx_members_user    ON group_members(discord_user_id);
CREATE INDEX IF NOT EXISTS idx_members_remind  ON group_members(reminder_sent, group_id);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_dt(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _row_to_group(row) -> Group:
    return Group(
        id=row[0],
        creator_discord_id=row[1],
        title=row[2],
        category=row[3],
        description=row[4],
        location=row[5],
        event_datetime_utc=_parse_dt(row[6]),
        minimum_players=row[7],
        maximum_players=row[8],
        status=GroupStatus(row[9]),
        cancellation_reason=row[10],
        created_at=_parse_dt(row[11]),
        updated_at=_parse_dt(row[12]),
        member_count=row[13],
    )


def _row_to_member(row) -> GroupMember:
    return GroupMember(
        id=row[0],
        group_id=row[1],
        discord_user_id=row[2],
        joined_at=_parse_dt(row[3]),
        attendance_confirmed=bool(row[4]),
        reminder_sent=bool(row[5]),
    )


class Database:
    def __init__(self, path: str):
        self.path = path
        self._conn: Optional[aiosqlite.Connection] = None
        self._lock = asyncio.Lock()

    async def connect(self):
        existed = os.path.exists(self.path)
        db_dir = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(db_dir, exist_ok=True)
        try:
            self._conn = await aiosqlite.connect(self.path)
        except Exception:
            logger.critical(
                "Could not open the database at %s. "
                "DATABASE_PATH must be a file such as /data/bgw_groups.db, "
                "and the bot must be able to write that directory.",
                self.path,
            )
            raise
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()
        async with self._conn.execute(
            """SELECT COUNT(*) FROM groups
               WHERE status IN ('OPEN', 'FULL', 'READY', 'STARTED')"""
        ) as cur:
            row = await cur.fetchone()
            active = row[0]
        if existed:
            logger.info(
                "Database connected at %s (%d active groups).",
                self.path,
                active,
            )
        else:
            logger.warning(
                "Database file did not exist and was created empty at %s. "
                "Previous events were not carried over.",
                self.path,
            )

    async def close(self):
        if self._conn:
            await self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if not self._conn:
            raise RuntimeError("Database not connected")
        return self._conn

    # ── Config ──────────────────────────────────────────────────────────────

    async def get_config(self, key: str) -> Optional[str]:
        async with self.conn.execute(
            "SELECT value FROM bot_config WHERE key = ?", (key,)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else None

    async def set_config(self, key: str, value: str):
        await self.conn.execute(
            "INSERT OR REPLACE INTO bot_config (key, value) VALUES (?, ?)",
            (key, value),
        )
        await self.conn.commit()

    # ── Group CRUD ──────────────────────────────────────────────────────────

    async def create_group(
        self,
        creator_id: int,
        title: str,
        category: str,
        description: str,
        location: Optional[str],
        event_dt: datetime,
        min_players: int,
        max_players: Optional[int],
    ) -> int:
        now = _now_iso()
        async with self._lock:
            async with self.conn.execute(
                """INSERT INTO groups
                   (creator_discord_id, title, category, description, location,
                    event_datetime_utc, minimum_players, maximum_players,
                    status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?)""",
                (
                    creator_id, title, category, description, location,
                    event_dt.isoformat(), min_players, max_players, now, now,
                ),
            ) as cur:
                group_id = cur.lastrowid
            await self.conn.commit()
        return group_id

    async def get_group(self, group_id: int) -> Optional[Group]:
        async with self.conn.execute(
            """SELECT g.id, g.creator_discord_id, g.title, g.category,
                      g.description, g.location, g.event_datetime_utc,
                      g.minimum_players, g.maximum_players, g.status,
                      g.cancellation_reason, g.created_at, g.updated_at,
                      COUNT(gm.id) AS member_count
               FROM groups g
               LEFT JOIN group_members gm ON g.id = gm.group_id
               WHERE g.id = ?
               GROUP BY g.id""",
            (group_id,),
        ) as cur:
            row = await cur.fetchone()
            return _row_to_group(row) if row else None

    async def get_active_groups(self) -> List[Group]:
        async with self.conn.execute(
            """SELECT g.id, g.creator_discord_id, g.title, g.category,
                      g.description, g.location, g.event_datetime_utc,
                      g.minimum_players, g.maximum_players, g.status,
                      g.cancellation_reason, g.created_at, g.updated_at,
                      COUNT(gm.id) AS member_count
               FROM groups g
               LEFT JOIN group_members gm ON g.id = gm.group_id
               WHERE g.status IN ('OPEN', 'FULL', 'READY', 'STARTED')
               GROUP BY g.id
               ORDER BY g.event_datetime_utc ASC"""
        ) as cur:
            rows = await cur.fetchall()
            return [_row_to_group(r) for r in rows]

    async def get_user_active_groups(self, user_id: int) -> List[Group]:
        async with self.conn.execute(
            """SELECT g.id, g.creator_discord_id, g.title, g.category,
                      g.description, g.location, g.event_datetime_utc,
                      g.minimum_players, g.maximum_players, g.status,
                      g.cancellation_reason, g.created_at, g.updated_at,
                      COUNT(gm2.id) AS member_count
               FROM groups g
               JOIN group_members gm  ON g.id = gm.group_id  AND gm.discord_user_id = ?
               LEFT JOIN group_members gm2 ON g.id = gm2.group_id
               WHERE g.status IN ('OPEN', 'FULL', 'READY', 'STARTED')
               GROUP BY g.id
               ORDER BY g.event_datetime_utc ASC""",
            (user_id,),
        ) as cur:
            rows = await cur.fetchall()
            return [_row_to_group(r) for r in rows]

    async def update_group(self, group_id: int, **kwargs):
        """Update arbitrary group columns."""
        if not kwargs:
            return
        set_clause = ", ".join(f"{k} = ?" for k in kwargs)
        values = list(kwargs.values()) + [_now_iso(), group_id]
        async with self._lock:
            await self.conn.execute(
                f"UPDATE groups SET {set_clause}, updated_at = ? WHERE id = ?",
                values,
            )
            await self.conn.commit()

    async def set_group_status(
        self,
        group_id: int,
        status: GroupStatus,
        cancellation_reason: Optional[str] = None,
    ):
        async with self._lock:
            await self.conn.execute(
                "UPDATE groups SET status = ?, cancellation_reason = ?, updated_at = ? WHERE id = ?",
                (status.value, cancellation_reason, _now_iso(), group_id),
            )
            await self.conn.commit()

    async def recompute_group_status(self, group: Group) -> GroupStatus:
        """Update status based on current member count. Only for pre-event states."""
        if group.status not in {GroupStatus.OPEN, GroupStatus.FULL, GroupStatus.READY}:
            return group.status
        new_status = group.compute_status()
        if new_status != group.status:
            await self.set_group_status(group.id, new_status)
        return new_status

    # ── Members ─────────────────────────────────────────────────────────────

    async def add_member(self, group_id: int, user_id: int) -> bool:
        """
        Atomically add a member to a group.
        Returns True on success, False if already a member.
        Raises ValueError if the group is full or not accepting members.
        """
        async with self._lock:
            # Fetch current state inside the lock
            async with self.conn.execute(
                """SELECT g.status, g.maximum_players, g.minimum_players,
                          COUNT(gm.id) AS cnt
                   FROM groups g
                   LEFT JOIN group_members gm ON g.id = gm.group_id
                   WHERE g.id = ?
                   GROUP BY g.id""",
                (group_id,),
            ) as cur:
                row = await cur.fetchone()

            if not row:
                raise ValueError("Group not found.")

            status = GroupStatus(row[0])
            max_p = row[1]
            min_p = row[2]
            count = row[3]

            if status not in {GroupStatus.OPEN, GroupStatus.FULL, GroupStatus.READY}:
                raise ValueError(f"This group is not accepting members (status: {status.value}).")

            if max_p is not None and count >= max_p:
                raise ValueError("This group is already full.")

            # Check already a member
            async with self.conn.execute(
                "SELECT 1 FROM group_members WHERE group_id = ? AND discord_user_id = ?",
                (group_id, user_id),
            ) as cur:
                if await cur.fetchone():
                    return False  # already joined

            # Insert member
            await self.conn.execute(
                """INSERT INTO group_members
                   (group_id, discord_user_id, joined_at, attendance_confirmed, reminder_sent)
                   VALUES (?, ?, ?, 0, 0)""",
                (group_id, user_id, _now_iso()),
            )

            # Update group status
            new_count = count + 1
            if max_p is not None and new_count >= max_p:
                new_status = GroupStatus.FULL.value
            elif new_count >= min_p:
                new_status = GroupStatus.READY.value
            else:
                new_status = GroupStatus.OPEN.value

            await self.conn.execute(
                "UPDATE groups SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, _now_iso(), group_id),
            )
            await self.conn.commit()
        return True

    async def remove_member(self, group_id: int, user_id: int) -> bool:
        """Remove a member. Returns True if they were removed, False if not a member."""
        async with self._lock:
            async with self.conn.execute(
                "DELETE FROM group_members WHERE group_id = ? AND discord_user_id = ?",
                (group_id, user_id),
            ) as cur:
                removed = cur.rowcount > 0

            if removed:
                # Recompute status
                async with self.conn.execute(
                    """SELECT g.status, g.maximum_players, g.minimum_players,
                              COUNT(gm.id) AS cnt
                       FROM groups g
                       LEFT JOIN group_members gm ON g.id = gm.group_id
                       WHERE g.id = ?
                       GROUP BY g.id""",
                    (group_id,),
                ) as cur:
                    row = await cur.fetchone()

                if row:
                    status = GroupStatus(row[0])
                    max_p = row[1]
                    min_p = row[2]
                    count = row[3]
                    if status in {GroupStatus.OPEN, GroupStatus.FULL, GroupStatus.READY}:
                        if max_p and count >= max_p:
                            new_status = GroupStatus.FULL.value
                        elif count >= min_p:
                            new_status = GroupStatus.READY.value
                        else:
                            new_status = GroupStatus.OPEN.value
                        await self.conn.execute(
                            "UPDATE groups SET status = ?, updated_at = ? WHERE id = ?",
                            (new_status, _now_iso(), group_id),
                        )

            await self.conn.commit()
        return removed

    async def get_members(self, group_id: int) -> List[GroupMember]:
        async with self.conn.execute(
            "SELECT id, group_id, discord_user_id, joined_at, attendance_confirmed, reminder_sent "
            "FROM group_members WHERE group_id = ? ORDER BY joined_at ASC",
            (group_id,),
        ) as cur:
            rows = await cur.fetchall()
            return [_row_to_member(r) for r in rows]

    async def is_member(self, group_id: int, user_id: int) -> bool:
        async with self.conn.execute(
            "SELECT 1 FROM group_members WHERE group_id = ? AND discord_user_id = ?",
            (group_id, user_id),
        ) as cur:
            return await cur.fetchone() is not None

    async def get_member_discord_ids(self, group_id: int) -> List[int]:
        async with self.conn.execute(
            "SELECT discord_user_id FROM group_members WHERE group_id = ? ORDER BY joined_at ASC",
            (group_id,),
        ) as cur:
            rows = await cur.fetchall()
            return [r[0] for r in rows]

    # ── Background task queries ──────────────────────────────────────────────

    async def get_pending_reminder_rows(self, before_dt: datetime) -> List[Tuple]:
        """
        Returns rows (group_id, group_title, category, event_dt, min_players,
        member_id, discord_user_id) for unsent reminders where event time <= before_dt.
        """
        async with self.conn.execute(
            """SELECT g.id, g.title, g.category, g.event_datetime_utc, g.minimum_players,
                      gm.id AS member_id, gm.discord_user_id
               FROM groups g
               JOIN group_members gm ON g.id = gm.group_id
               WHERE g.status IN ('OPEN', 'FULL', 'READY')
               AND g.event_datetime_utc <= ?
               AND gm.reminder_sent = 0""",
            (before_dt.isoformat(),),
        ) as cur:
            return await cur.fetchall()

    async def mark_reminder_sent(self, member_id: int):
        await self.conn.execute(
            "UPDATE group_members SET reminder_sent = 1 WHERE id = ?",
            (member_id,),
        )
        await self.conn.commit()

    async def get_groups_past_event_time(self) -> List[Group]:
        """Active groups (OPEN/FULL/READY) whose event time has passed."""
        now = _now_iso()
        async with self.conn.execute(
            """SELECT g.id, g.creator_discord_id, g.title, g.category,
                      g.description, g.location, g.event_datetime_utc,
                      g.minimum_players, g.maximum_players, g.status,
                      g.cancellation_reason, g.created_at, g.updated_at,
                      COUNT(gm.id) AS member_count
               FROM groups g
               LEFT JOIN group_members gm ON g.id = gm.group_id
               WHERE g.status IN ('OPEN', 'FULL', 'READY')
               AND g.event_datetime_utc < ?
               GROUP BY g.id""",
            (now,),
        ) as cur:
            rows = await cur.fetchall()
            return [_row_to_group(r) for r in rows]

    async def get_started_groups_past_completion(self, hours: int) -> List[Group]:
        """STARTED groups older than `hours` hours."""
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        async with self.conn.execute(
            """SELECT g.id, g.creator_discord_id, g.title, g.category,
                      g.description, g.location, g.event_datetime_utc,
                      g.minimum_players, g.maximum_players, g.status,
                      g.cancellation_reason, g.created_at, g.updated_at,
                      COUNT(gm.id) AS member_count
               FROM groups g
               LEFT JOIN group_members gm ON g.id = gm.group_id
               WHERE g.status = 'STARTED'
               AND g.event_datetime_utc < ?
               GROUP BY g.id""",
            (cutoff,),
        ) as cur:
            rows = await cur.fetchall()
            return [_row_to_group(r) for r in rows]

    async def purge_old_inactive_groups(self, retention_days: int):
        """Delete groups and their members that have been inactive for retention_days days."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
        async with self._lock:
            await self.conn.execute(
                """DELETE FROM group_members WHERE group_id IN (
                       SELECT id FROM groups
                       WHERE status IN ('CANCELLED', 'COMPLETED', 'EXPIRED')
                       AND updated_at < ?
                   )""",
                (cutoff,),
            )
            await self.conn.execute(
                """DELETE FROM groups
                   WHERE status IN ('CANCELLED', 'COMPLETED', 'EXPIRED')
                   AND updated_at < ?""",
                (cutoff,),
            )
            await self.conn.commit()

    # ── Board messages (multi-channel) ───────────────────────────────────────

    async def get_all_board_messages(self) -> List[Tuple[int, int]]:
        """Return all (channel_id, message_id) pairs for active board embeds."""
        async with self.conn.execute(
            "SELECT channel_id, message_id FROM board_messages"
        ) as cur:
            return [(r[0], r[1]) for r in await cur.fetchall()]

    async def set_board_message(self, channel_id: int, message_id: int):
        await self.conn.execute(
            "INSERT OR REPLACE INTO board_messages (channel_id, message_id) VALUES (?, ?)",
            (channel_id, message_id),
        )
        await self.conn.commit()

    async def remove_board_message(self, channel_id: int):
        await self.conn.execute(
            "DELETE FROM board_messages WHERE channel_id = ?", (channel_id,)
        )
        await self.conn.commit()
