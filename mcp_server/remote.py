"""MARES MCP server, hosted (HTTP) edition.

Same three tools as server.py, but reachable over the internet instead of only on
your own machine. This is what you deploy to Render so an AI assistant anywhere
(and, on Sunday, the voice agent) can connect to MARES.

It reuses the exact same FastMCP instance and tools from server.py, so there is no
second copy of the logic to keep in sync. The only additions here are:
  - HTTP transport (Streamable HTTP, the standard remote-MCP transport)
  - a secret-token check, so only clients that know the token can connect
  - a /health endpoint for the host's uptime check

Environment variables the host needs:
  - DASHBOARD_DATABASE_URL : your read-only database URL (same as the dashboard)
  - MARES_MCP_TOKEN        : a long random secret; clients must present it
  - PORT                   : set automatically by Render

The token may be sent either as a header (Authorization: Bearer <token>) or as a
query parameter (?token=<token>), so it works with clients that only accept a URL.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from urllib.parse import parse_qs

# Keep ONNX runtime (the embedding model) lean on a small free box.
os.environ.setdefault("OMP_NUM_THREADS", "1")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

from server import mcp  # type: ignore  # noqa: E402 - reuse the same tools, registered once

TOKEN = os.environ.get("MARES_MCP_TOKEN")

_UNAUTHORIZED = b'{"error":"unauthorized"}'
_OK = b'{"status":"ok"}'


async def _send_json(send, status: int, body: bytes) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class TokenGate:
    """Plain ASGI middleware: lets /health through, requires the token elsewhere.

    Written at the ASGI level (not Starlette's BaseHTTPMiddleware) so it does not
    buffer the streaming MCP responses.
    """

    def __init__(self, app, token: str | None):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            # Pass lifespan and websocket scopes straight through untouched.
            return await self.app(scope, receive, send)

        if scope.get("path") == "/health":
            return await _send_json(send, 200, _OK)

        if self.token and self._supplied(scope) != self.token:
            return await _send_json(send, 401, _UNAUTHORIZED)

        return await self.app(scope, receive, send)

    @staticmethod
    def _supplied(scope) -> str | None:
        headers = dict(scope.get("headers") or [])
        auth = headers.get(b"authorization", b"").decode()
        if auth.startswith("Bearer "):
            return auth[len("Bearer "):]
        token = parse_qs(scope.get("query_string", b"").decode()).get("token")
        return token[0] if token else None


def _allowed_hosts() -> list[str]:
    """Host names this server answers to.

    The MCP library protects against DNS rebinding by checking the Host header,
    and by default trusts only localhost. Online, requests arrive addressed to the
    public name (e.g. mares-fjk4.onrender.com), which Render exposes as
    RENDER_EXTERNAL_HOSTNAME. MARES_PUBLIC_HOST overrides it on other hosts.
    """
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    public = os.environ.get("MARES_PUBLIC_HOST") or os.environ.get("RENDER_EXTERNAL_HOSTNAME")
    if public:
        hosts += [public, f"{public}:*"]
    return hosts


# Must be set before streamable_http_app() is built: the app reads it then.
mcp.settings.transport_security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=_allowed_hosts(),
    allowed_origins=["https://claude.ai", "http://localhost:*", "http://127.0.0.1:*"],
)

# streamable_http_app() serves the MCP endpoint at /mcp and carries its own
# lifespan (the session manager); wrapping it preserves that lifespan.
app = TokenGate(mcp.streamable_http_app(), TOKEN)


if __name__ == "__main__":
    import uvicorn

    if not TOKEN:
        print("WARNING: MARES_MCP_TOKEN is not set, so the server is OPEN to anyone.",
              file=sys.stderr)
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host="0.0.0.0", port=port, log_level="info")
