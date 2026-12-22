# Deploy on a small VPS

This runs the server plus Caddy (automatic HTTPS) with Docker Compose. After the one-time setup, deploying is
`git pull` and `docker compose up -d --build`.

## Before you start
- **Technion's permission.** The extension logs students in as the official Moodle mobile app, and the server stores a
  token that gives full access to their Moodle account. Ask the Moodle admins before sharing this beyond you and a few
  friends.
- **Pick a domain name you will keep.** Every user's private link and the installed extension contain it. If you change
  the domain later, every link and every installed extension stops working and everyone reconnects. A free subdomain is
  fine for a private beta; buy a cheap domain before you invite many people.

## 1. The server
- **Ubuntu 24.04 LTS**, 1 vCPU and at least 1 GB of RAM (2 GB makes the image build comfortable). This is a small load.
- **Region:** the closest to Technion you can get. Technion's Moodle drops a share of new connections, and a distant or
  cloud address can be worse. You will measure this in step 3, so you can try a cheap server first and discard it.
- Open **ports 22, 80 and 443** in the provider's firewall/security group as well as on the server. Caddy needs port 80
  to get its certificate, even though users only use 443.

## 2. A free domain
Use any free subdomain service that lets you point a hostname at your server's IP address (for example DuckDNS):
create a name such as `technion-mcp.duckdns.org` and set its IP to the server's public IP. Check it from your laptop:

    nslookup technion-mcp.duckdns.org      # must show your server's IP

## 3. Prepare the server and test Moodle from it
    sudo ufw allow 22 && sudo ufw allow 80 && sudo ufw allow 443 && sudo ufw --force enable
    curl -fsSL https://get.docker.com | sudo sh
    sudo usermod -aG docker $USER          # log out and in again afterwards
    git clone https://github.com/yoraiyaniv/TechnionMCP.git && cd TechnionMCP

    python3 scripts/probe_moodle.py        # run it a few times, at different hours

Read the verdict. **GOOD** or **OK** means go ahead. **POOR** or **BAD** means this server cannot reliably reach
Moodle: use another region or provider before going further.

## 4. Start it
    cd deploy
    ./init-env.sh technion-mcp.duckdns.org       # your domain; writes .env with a fresh encryption key
    docker compose up -d --build
    docker compose logs -f caddy                 # wait for "certificate obtained", then Ctrl+C
    curl https://technion-mcp.duckdns.org/healthz   # {"ok":true}

**Immediately copy `TECHNION_MCP_SECRET_KEY` from `deploy/.env` into a password manager, off the server.** It encrypts
every stored login. If it is lost, every user has to reconnect, and a backup is useless without it.

If the certificate does not appear: the domain does not point at the server yet (step 2), or port 80/443 is blocked by
the provider's firewall.

## 5. Use it
Open `https://your-domain/`. Install the extension from the page (Developer mode, Load unpacked), connect Moodle and/or
CheeseFork, and add the link to Claude or any other app (the page explains each). Try a real tool call before
inviting anyone.

## 6. Backups (do this on day one)
    crontab -e
    0 3 * * * /home/YOU/TechnionMCP/deploy/backup.sh >> /home/YOU/tmcp-backup.log 2>&1

`backup.sh` makes a consistent copy of the database into `deploy/backups/` and keeps 14 days. **Copy that folder off the
server** (another machine, or cloud storage with `rclone`): backups that live only on the server die with it. The file
holds hashed links and encrypted tokens, so it is useless without the key. **Test a restore once:**

    ./restore.sh backups/users-YYYYmmdd-HHMMSS.db

## 7. Updating
    cd TechnionMCP && git pull --ff-only
    cd deploy && docker compose up -d --build

Users stay connected (their data is on a Docker volume). The server is down for a few seconds during the restart.

## 8. Running it
- **Uptime:** point a free uptime monitor at `https://your-domain/healthz` and have it email you.
- **Logs:** `docker compose logs --tail 100 app`. The app writes no request lines, and Caddy's logs have request
  details stripped, because the URL path is a user's private link. Do not add access logging.
- **Restart:** `docker compose restart`. **Stop everything:** `docker compose down` (add `-v` only if you want to
  delete all user data).
- **Disk:** the database is tiny. Docker images are what fill a small disk; `docker image prune` clears old ones.
- **One server only.** The user store is a single SQLite file, so do not run two copies of the app.

## When an app says "something went wrong" and you cannot tell why
The server writes no request log, because the URL path is a user's private link. To see what a client actually sends,
turn on a **redacted** log for a few minutes (keys and link secrets are removed; you see only method, path and status):

    cd ~/TechnionMCP/deploy
    sh debug-log.sh on        # then try the failing app once
    sh debug-log.sh show      # e.g.  POST /mcp -> 401
    sh debug-log.sh off       # always turn it off again

Reading it: no lines means the app never reached the server; `POST / -> 405` means its address is missing `/mcp`;
`POST /mcp -> 401` means the key is wrong or missing; `200` means the server is fine.

## Troubleshooting
| Symptom | Likely cause |
| --- | --- |
| Browser says the certificate is invalid, or Caddy logs repeat certificate errors | DNS does not point at the server yet, or ports 80/443 are blocked |
| `502` from the site | the app container is down: `docker compose ps`, `docker compose logs app` |
| Moodle tools time out or fail now and then | run `python3 scripts/probe_moodle.py` again; the connection to Moodle is flaky (the server already retries) |
| "Moodle login expired" in a tool | the user's Moodle token ran out: they reconnect from the extension or the setup page |
| Everyone gets 429 "too many requests" | `FORWARDED_ALLOW_IPS` is missing, so every visitor looks like one address (the compose file sets it) |
