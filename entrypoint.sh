#!/bin/sh
# Stay root so SQLite can create the database on the Railway volume.
set -e
exec python -m bot.main
