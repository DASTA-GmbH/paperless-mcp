"""HTTP-App (Streamable HTTP), stdio-Modus und Startpunkt."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import ASGIApp

from . import __version__
from .auth import BearerTokenMiddleware
from .config import ConfigError, Settings
from .server import build_server

log = logging.getLogger("paperless_mcp")


def create_app(settings: Settings, client=None) -> ASGIApp:
    mcp = build_server(settings, client)

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "version": __version__,
                "permissions": sorted(p.value for p in settings.permissions),
            }
        )

    security = None
    if settings.allowed_hosts:
        security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(settings.allowed_hosts),
            allowed_origins=[f"http://{h}" for h in settings.allowed_hosts]
            + [f"https://{h}" for h in settings.allowed_hosts],
        )

    app: ASGIApp = mcp.streamable_http_app(
        streamable_http_path=settings.path,
        # Upload-Requests tragen die Datei als Base64 (~1,37x Größe) im JSON-Body.
        max_request_body_size=int(settings.max_upload_mb * 1.4 * 1024 * 1024) + 1024 * 1024,
        transport_security=security,
        host=settings.host,
    )
    if settings.auth_token:
        app = BearerTokenMiddleware(app, settings.auth_token)
    return app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="paperless-mcp", description="MCP-Server für Paperless-ngx")
    parser.add_argument(
        "--transport",
        choices=["http", "stdio"],
        help="Transport; überschreibt MCP_TRANSPORT (Standard: http)",
    )
    parser.add_argument("--stdio", action="store_true", help="Kurzform für --transport stdio")
    parser.add_argument("--version", action="version", version=f"paperless-mcp {__version__}")
    args = parser.parse_args(argv)

    env = dict(os.environ)
    if args.stdio:
        env["MCP_TRANSPORT"] = "stdio"
    elif args.transport:
        env["MCP_TRANSPORT"] = args.transport

    try:
        settings = Settings.from_env(env)
    except ConfigError as exc:
        print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
        sys.exit(2)

    # Logs immer nach stderr: Bei stdio gehört stdout allein dem MCP-Protokoll.
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )
    perms = ", ".join(sorted(p.value for p in settings.permissions))
    log.info("paperless-mcp %s (%s) → %s | Rechte: %s", __version__, settings.transport, settings.paperless_url, perms)

    if settings.transport == "stdio":
        build_server(settings).run("stdio")
        return

    if not settings.auth_token:
        log.warning("MCP_ALLOW_NO_AUTH aktiv – der Endpunkt ist ohne Token erreichbar!")

    import uvicorn

    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        proxy_headers=True,
    )
