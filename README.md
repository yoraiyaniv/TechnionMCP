# technion-mcp

One MCP server for Technion tools: Moodle and CheeseFork, local or hosted. The hosted server exposes both behind a single private link per user.

## Hosted (single setup page)
Users open the server's home page and follow three steps on it: install the extension (the page serves
`/extension.zip`, pre-configured with the server's address), connect **Moodle** and/or **CheeseFork**, and paste the
private link it shows into Claude → Settings → Connectors → Add custom connector. Tools are named `moodle_*` and
`cheesefork_*`; a service the user has not connected returns a clear "not connected" error.

**Moodle** uses the extension too: Moodle's SSO ends in a redirect to `moodlemobile://token=...`, which a web page
cannot receive. The extension opens the login tab, reads that redirect with `webRequest`, and sends it to the server,
which checks it against a single-use passport and stores the token encrypted. **CheeseFork** is connected while the
user is signed in on cheesefork.cf, as before.

Run the server:

    pip install '.[hosted]'
    export TECHNION_MCP_SECRET_KEY=$(python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())")
    export TECHNION_MCP_PUBLIC_URL=https://your.domain      # must be HTTPS in production
    export TECHNION_MCP_DB=/data/users.db
    technion-mcp-hosted

Optional: `TECHNION_MCP_MOODLE_SITE` (default `https://moodle26.technion.ac.il`; if you change it, also change
`MOODLE_SITE` in `extension/config.js` and `host_permissions` in `extension/manifest.json`).

Keep `TECHNION_MCP_SECRET_KEY` safe and stable: it encrypts every stored CheeseFork refresh token and Moodle token,
and losing it locks everyone out. The connector link is a bearer secret: anyone with it can edit that user's calendar
and read their Moodle account. Moodle tokens last until the site's admin-set expiry; users reconnect when a tool
reports an invalid token. Check with Technion's admins before offering this to many students.

Test the extension logic with `node --test extension/test`.

### Deploying with Docker
    docker build -t technion-mcp .
    docker run -d --name technion-mcp --restart unless-stopped -p 127.0.0.1:8000:8000 \
      -v technion-mcp-data:/data \
      -e TECHNION_MCP_SECRET_KEY=... -e TECHNION_MCP_PUBLIC_URL=https://your.domain \
      technion-mcp

Before choosing a host, run `python3 scripts/probe_moodle.py` on it (standard library only). Technion's Moodle drops
a share of new connections, and the result differs by network and by time of day, so run it a few times at
different hours. If it reports a certificate problem, the probing machine's Python lacks a CA bundle: follow the
hint it prints.

**For a complete small-VPS setup (Docker Compose with Caddy and automatic HTTPS, backups, restore, updating, troubleshooting), follow [`deploy/README.md`](deploy/README.md).** The rest of this section explains the pieces.

Put an HTTPS reverse proxy (Caddy, nginx) in front. Two things matter there: do not log request paths (the path
`/mcp/<secret>` is the user's private link; the app itself runs with access logging off), and set
`FORWARDED_ALLOW_IPS` to the proxy's address so rate limits see real client addresses. `GET /healthz` is the
health check. Run a single instance: the user store is one SQLite file on the `/data` volume, so back that up
daily together with an offline copy of `TECHNION_MCP_SECRET_KEY`, and test a restore. `/api/start` and the Moodle
endpoints are rate-limited per client address (60 and 120 per hour).

## Using the link in other apps
The private link is a standard remote (streamable HTTP) MCP server with no extra sign-in, so any app that supports
remote MCP servers can use it. The setup page shows these steps with the user's own link filled in. Put the link in
user-level settings, never in a project folder that gets shared or committed.

| App | How |
| --- | --- |
| Claude (claude.ai, desktop) | Settings → Connectors → Add custom connector, paste the link |
| Claude Code | `claude mcp add --transport http technion <link>` |
| ChatGPT | Settings → Connectors (Apps) → Advanced → Developer mode on; create a connector with the link, authentication **No authentication**; enable it in the chat. Needs a plan or workspace that allows custom connectors |
| Cursor | `~/.cursor/mcp.json`: `{"mcpServers": {"technion": {"url": "<link>"}}}` |
| VS Code (Copilot) | Command Palette → **MCP: Add Server** → HTTP, or user `mcp.json`: `{"servers": {"technion": {"type": "http", "url": "<link>"}}}` |
| Gemini CLI | `~/.gemini/settings.json`: `{"mcpServers": {"technion": {"httpUrl": "<link>"}}}`, then `/mcp` to check |
| Codex | `codex mcp add technion --url <link>` |
| Muse (Meta) | In a **new** Muse chat, ask it to create a custom connector for `https://your-domain/mcp` with the key sent as `Authorization: Bearer <key>` and not in the URL; tap **Connect** on the card and paste only the key (the last part of your link) into the secure dialog. Verified end to end with Moodle and CheeseFork. Read Meta's note in that dialog first: connector data becomes part of your AI interactions, which Meta uses to improve its AI |

Only Muse has been tried against this server end to end; the other rows come from each app's public docs. Muse's secure store
fills your real key in for HTTP headers but sent a placeholder when the key was part of the URL, so give Muse the key as an
`Authorization: Bearer` header. Don't paste the key into a Muse chat message, which keeps it in the history (if you did, use
"Disconnect and delete my data" and connect again for a new one). The server has to be on a public HTTPS address for any
hosted app (Claude, ChatGPT, Muse) to reach it.

## Local
    technion-mcp cheesefork-login   # needs a pasted token, see hosted flow
    technion-mcp serve

Note: this relies on CheeseFork's undocumented storage format and may break if the site changes.
