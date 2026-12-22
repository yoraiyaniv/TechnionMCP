#!/bin/sh
# Replace the user database with a backup file.   Usage: ./restore.sh backups/users-YYYYmmdd-HHMMSS.db
set -eu
cd "$(dirname "$0")"
[ $# -eq 1 ] && [ -f "$1" ] || { echo "Usage: $0 path/to/backup.db" >&2; exit 2; }
docker compose stop app
docker compose cp "$1" app:/data/users.db
docker compose start app
docker compose exec -T -u root app chown app /data/users.db
docker compose restart app
echo "restored from $1"
