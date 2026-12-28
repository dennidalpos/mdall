"""Keep web pages open in the user's browser away from the window's local server."""

from __future__ import annotations

from urllib.parse import urlsplit

_LOCAL = {"127.0.0.1", "localhost"}
_SECURITY_HEADERS = (
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
)


class LocalOnly:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] in ("http", "websocket"):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
            host = headers.get("host", "")
            origin = headers.get("origin")
            # Another site can reach this port, but it cannot fake these two headers.
            if urlsplit(f"//{host}").hostname not in _LOCAL or (origin and urlsplit(origin).netloc != host):
                if scope["type"] == "websocket":
                    await receive()
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await send({"type": "http.response.start", "status": 403, "headers": []})
                    await send({"type": "http.response.body", "body": b""})
                return

            async def framed(message) -> None:
                if message["type"] == "http.response.start":
                    existing_headers = list(message.get("headers") or [])
                    existing_names = {name.lower() for name, _ in existing_headers}
                    extra = [(name, value) for name, value in _SECURITY_HEADERS if name not in existing_names]
                    message["headers"] = [*existing_headers, *extra]
                await send(message)

            await self.app(scope, receive, framed)
        else:
            await self.app(scope, receive, send)
