"""Print a strong random secret to use as MARES_MCP_TOKEN.

    python mcp_server/gen_token.py

Copy the value into Render's environment variable (if you are not letting Render
generate one) and into your connector URL. Keep it out of git.
"""

import secrets

if __name__ == "__main__":
    print(secrets.token_urlsafe(32))
