#!/bin/sh
# Consistent copy of the user database into deploy/backups/, keeping 14 days. Run from cron (see README).
# The file holds hashed links and encrypted tokens, so it is useless without TECHNION_MCP_SECRET_KEY, but still copy it off this server.
set -eu
cd "$(dirname "$0")"
mkdir -p backups
name="users-$(date +%Y%m%d-%H%M%S).db"
docker compose exec -T app python -c '
import os, sqlite3, sys
src = sqlite3.connect(os.environ["TECHNION_MCP_DB"])
dst = sqlite3.connect(sys.argv[1])
src.backup(dst)  # safe while the app is running
dst.close()
' "/tmp/$name"
docker compose cp "app:/tmp/$name" "backups/$name"
docker compose exec -T app rm -f "/tmp/$name"
find backups -name 'users-*.db' -mtime +14 -delete
echo "backup written: deploy/backups/$name"
