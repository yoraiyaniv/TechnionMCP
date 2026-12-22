# technion-mcp

MCP servers for Technion tools: Moodle (local) and CheeseFork (local or hosted).

## Hosted CheeseFork (no install for users)
Users open your site, click **Get started**, drag the "Connect CheeseFork" bookmark to their bookmarks bar,
click it while signed in on cheesefork.cf, then paste their private connector link into
Claude → Settings → Connectors → Add custom connector.

Run the server:

    pip install '.[hosted]'
    export TECHNION_MCP_SECRET_KEY=$(python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())")
    export TECHNION_MCP_PUBLIC_URL=https://your.domain      # must be HTTPS in production
    export TECHNION_MCP_DB=/data/users.db
    technion-mcp-hosted

Keep `TECHNION_MCP_SECRET_KEY` safe and stable: it encrypts every stored CheeseFork refresh token, and losing it
locks everyone out. The connector link is a bearer secret; anyone with it can edit that user's calendar.

## Local
    technion-mcp cheesefork-login   # needs a pasted token, see hosted flow
    technion-mcp serve

Note: this relies on CheeseFork's undocumented storage format and may break if the site changes.
