import os
import logging

logger = logging.getLogger(__name__)


class Config:
    def __init__(self):
        self.discord_token: str = self._require("DISCORD_TOKEN")
        self.guild_id: int = int(self._require("DISCORD_GUILD_ID"))
        self.group_finder_channel_id: int = int(self._require("GROUP_FINDER_CHANNEL_ID"))
        self.database_path: str = self._database_path()
        self.timezone: str = os.environ.get("TIMEZONE", "UTC")

        # Minutes before event to send reminder
        self.reminder_minutes: int = int(os.environ.get("REMINDER_MINUTES", "15"))

        # Hours after STARTED before auto-marking COMPLETED
        self.auto_complete_hours: int = int(os.environ.get("AUTO_COMPLETE_HOURS", "4"))

        # Days to retain finished/cancelled groups in DB before purge
        self.retention_days: int = int(os.environ.get("RETENTION_DAYS", "30"))

    @staticmethod
    def _database_path() -> str:
        explicit = os.environ.get("DATABASE_PATH")
        volume = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")
        if explicit:
            path = explicit
        elif volume:
            path = volume.rstrip("/\\") + "/bgw_groups.db"
        else:
            path = "/data/bgw_groups.db"

        path = path.rstrip("/\\")
        # A volume mount path was given instead of a database file.
        if not path.endswith(".db"):
            path = path + "/bgw_groups.db"

        on_railway = bool(os.environ.get("RAILWAY_ENVIRONMENT"))
        if on_railway and not volume:
            logger.critical(
                "No Railway volume is attached. Events are stored in SQLite and "
                "will be wiped on the next deploy. Add a volume mounted at /data."
            )
        logger.info("Using database file %s", path)
        return path

    @staticmethod
    def _require(key: str) -> str:
        value = os.environ.get(key)
        if not value:
            raise ValueError(
                f"Required environment variable {key!r} is not set. "
                "Check your Railway variables or .env file."
            )
        return value
