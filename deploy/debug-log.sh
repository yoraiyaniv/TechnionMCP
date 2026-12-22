#!/bin/sh
# Temporarily log every request WITHOUT secrets, to see what a client that cannot connect actually sends.
#   sh debug-log.sh on      start logging (method, path, status; keys and link secrets are redacted)
#   sh debug-log.sh show    print the recent requests, one per line (optional: sh debug-log.sh show 30m)
#   sh debug-log.sh off     stop logging and restore the Caddyfile
set -eu
cd "$(dirname "$0")"
BEGIN='	# BEGIN debug-log (undo with: sh debug-log.sh off)'
END='	# END debug-log'

case "${1:-}" in
  on)
    if grep -q 'BEGIN debug-log' Caddyfile; then echo "already on"; exit 0; fi
    awk -v begin="$BEGIN" -v end="$END" '
      { print }
      /^\tencode gzip$/ && !done {
        print begin
        print "\tlog {"
        print "\t\toutput stdout"
        print "\t\tformat filter {"
        print "\t\t\twrap json"
        print "\t\t\tfields {"
        print "\t\t\t\trequest>uri regexp ^(/mcp)/.+ $1/REDACTED"
        print "\t\t\t\trequest>headers>Authorization delete"
        print "\t\t\t\trequest>headers>X-Api-Key delete"
        print "\t\t\t\trequest>headers>Cookie delete"
        print "\t\t\t\trequest>remote_ip delete"
        print "\t\t\t\trequest>client_ip delete"
        print "\t\t\t\trequest>remote_port delete"
        print "\t\t\t}"
        print "\t\t}"
        print "\t}"
        print end
        done = 1
      }' Caddyfile > Caddyfile.tmp
    grep -q 'BEGIN debug-log' Caddyfile.tmp || { rm -f Caddyfile.tmp; echo "could not find where to insert the log block" >&2; exit 1; }
    # Overwrite in place (do NOT mv): the container has this single file mounted, and mv would leave it reading the old one.
    cat Caddyfile.tmp > Caddyfile && rm -f Caddyfile.tmp
    docker compose restart caddy
    echo "Logging is ON. Try the failing client now, then run: sh debug-log.sh show"
    ;;
  off)
    awk '/BEGIN debug-log/ {skip=1} !skip {print} /END debug-log/ {skip=0}' Caddyfile > Caddyfile.tmp
    cat Caddyfile.tmp > Caddyfile && rm -f Caddyfile.tmp
    docker compose restart caddy
    echo "Logging is OFF and the Caddyfile is back to normal."
    ;;
  show)
    out=$(docker compose logs --no-log-prefix --since "${2:-10m}" caddy | grep 'handled request' \
      | sed -E 's/.*"method":"([A-Z]+)".*"uri":"([^"]*)".*"status":([0-9]+).*/\1 \2 -> \3/' || true)
    if [ -n "$out" ]; then echo "$out"; else echo "No requests logged. Is logging on (sh debug-log.sh on)? If it is, the client never reached this server."; fi
    ;;
  *)
    echo "Usage: sh debug-log.sh on | off | show [since, e.g. 30m]" >&2
    exit 2
    ;;
esac
