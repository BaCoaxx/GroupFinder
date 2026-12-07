#!/bin/sh
# Railway volumes are owned by root. The bot runs as botuser, so the
# database directory has to be handed over before SQLite opens it.
set -e

dirs="/data"
if [ -n "$RAILWAY_VOLUME_MOUNT_PATH" ]; then
  dirs="$dirs $RAILWAY_VOLUME_MOUNT_PATH"
fi
if [ -n "$DATABASE_PATH" ]; then
  dirs="$dirs $(dirname "$DATABASE_PATH")"
fi

for dir in $dirs; do
  case "$dir" in
    /|.) continue ;;
  esac
  mkdir -p "$dir"
  chown botuser:botuser "$dir"
done

exec runuser -u botuser -- python -m bot.main
