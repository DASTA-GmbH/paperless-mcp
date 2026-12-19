"""Bearer-Token-Prüfung als schlanke ASGI-Middleware."""

from __future__ import annotations

import hmac
import json
from collections.abc import Iterable

from starlette.types import ASGIApp, Receive, Scope, Send


class BearerTokenMiddleware:
    """Lässt HTTP-Requests nur mit `Authorization: Bearer <token>` durch.

    Pfade in `public_paths` (z. B. /health) sind ohne Token erreichbar.
    Lifespan- und andere Nicht-HTTP-Scopes werden unverändert durchgereicht.
    """

    def __init__(self, app: ASGIApp, token: str, public_paths: Iterable[str] = ("/health",)):
        self.app = app
        self._token = token.encode()
        self._public = frozenset(public_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") in self._public:
            await self.app(scope, receive, send)
            return

        provided = b""
        for name, value in scope.get("headers", []):
            if name == b"authorization":
                scheme, _, credentials = value.partition(b" ")
                if scheme.lower() == b"bearer":
                    provided = credentials.strip()
                break

        if provided and hmac.compare_digest(provided, self._token):
            await self.app(scope, receive, send)
            return

        body = json.dumps({"error": "unauthorized", "message": "Gültiges Bearer-Token erforderlich."}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b'Bearer realm="paperless-mcp"'),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
