# technion-mcp

MCP servers for Technion tools: Moodle (local) and CheeseFork (local or hosted).

## Hosted CheeseFork (single setup page)
Users open the server's home page and follow three steps on it: install the extension (the page serves
`/extension.zip`, pre-configured with the server's address), press **Connect** while signed in to cheesefork.cf,
and paste the private link it shows into Claude → Settings → Connectors → Add custom connector.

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
