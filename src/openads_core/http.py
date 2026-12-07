"""Serving the MCP server over HTTP: who may connect.

Over stdio the server is a child of the user's own Claude app. Over HTTP anything that can reach the
port can read ad-server data and, when writes are enabled, ask for changes. So:

- bound to this machine only (the default), no token is needed; the SDK refuses requests whose Host
  header is not localhost, which stops a web page from reaching it through DNS rebinding;
- bound to any other address, a bearer token is mandatory (``OPENADS_HTTP_TOKEN``), and the server
  refuses to start without one;
- with a token set, every request must carry it, whatever the address.
"""

from __future__ import annotations

import hmac
import ipaddress
import os
from typing import Any

TOKEN_ENV = "OPENADS_HTTP_TOKEN"
MIN_TOKEN_CHARS = 24


def is_loopback(host: str) -> bool:
    h = host.strip().strip("[]").lower()
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def required_token(host: str) -> str | None:
    """The token requests must carry, or None. ValueError when one is needed and missing or weak."""
    token = os.environ.get(TOKEN_ENV, "").strip()
    if token and len(token) < MIN_TOKEN_CHARS:
        raise ValueError(
            f"{TOKEN_ENV} must be at least {MIN_TOKEN_CHARS} characters; use a long random value"
        )
    if not token and not is_loopback(host):
        raise ValueError(
            f"refusing to serve on {host} without a token: anyone who can reach the port could "
            f"read your ad-server data. Set {TOKEN_ENV} to a long random value (clients send it "
            f"as 'Authorization: Bearer <token>'), or bind to 127.0.0.1."
        )
    return token or None


class BearerAuth:
    """ASGI wrapper: 401 unless the request carries ``Authorization: Bearer <token>``."""

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        given = dict(scope.get("headers") or []).get(b"authorization", b"")
        if hmac.compare_digest(given, self._expected):
            await self.app(scope, receive, send)
            return
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send(
            {"type": "http.response.body", "body": b'{"error":"missing or wrong bearer token"}'}
        )


def serve_http(
    server: Any, host: str, port: int
) -> None:  # pragma: no cover - starts a real server
    import uvicorn

    token = required_token(host)
    app = server.streamable_http_app(host=host)
    uvicorn.run(BearerAuth(app, token) if token else app, host=host, port=port, log_level="info")
