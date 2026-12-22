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

Put an HTTPS reverse proxy (Caddy, nginx) in front. Two things matter there: do not log request paths (the path
`/mcp/<secret>` is the user's private link; the app itself runs with access logging off), and set
`FORWARDED_ALLOW_IPS` to the proxy's address so rate limits see real client addresses. `GET /healthz` is the
health check. Run a single instance: the user store is one SQLite file on the `/data` volume, so back that up
daily together with an offline copy of `TECHNION_MCP_SECRET_KEY`, and test a restore. `/api/start` and the Moodle
endpoints are rate-limited per client address (60 and 120 per hour).

## Local
    technion-mcp cheesefork-login   # needs a pasted token, see hosted flow
    technion-mcp serve

Note: this relies on CheeseFork's undocumented storage format and may break if the site changes.
