#!/bin/sh
# Create deploy/.env with your domain and a fresh encryption key.   Usage: ./init-env.sh your.domain
set -eu
cd "$(dirname "$0")"
[ $# -eq 1 ] || { echo "Usage: $0 your.domain.example" >&2; exit 2; }
if [ -e .env ]; then
  echo ".env already exists, not touching it: its key encrypts every stored login and a new key would lock everyone out." >&2
  exit 1
fi
key=$(head -c 32 /dev/urandom | base64 | tr '+/' '-_')   # a Fernet key: 32 random bytes, url-safe base64
umask 077
printf 'DOMAIN=%s\nTECHNION_MCP_SECRET_KEY=%s\n' "$1" "$key" > .env
echo "Wrote deploy/.env (readable only by you)."
echo "Copy TECHNION_MCP_SECRET_KEY somewhere safe and OFF this server now (a password manager). Backups are useless without it."
