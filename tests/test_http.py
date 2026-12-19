"""End-to-End über HTTP: Auth-Middleware, /health und MCP-Handshake."""

from __future__ import annotations

import socket
import threading
import time

import httpx
import pytest
import uvicorn

from fake_paperless import FakePaperless
from paperless_mcp.app import create_app
from paperless_mcp.client import PaperlessClient
from paperless_mcp.config import Settings

TOKEN = "t" * 32


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def base_url():
    fake = FakePaperless()
    settings = Settings(
        paperless_url="http://paperless:8000", paperless_token="secret", auth_token=TOKEN, host="127.0.0.1"
    )
    app = create_app(settings, PaperlessClient(settings, transport=fake.transport()))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def test_health_is_public(base_url):
    r = httpx.get(f"{base_url}/health")
    assert r.status_code == 200
    assert r.json()["permissions"] == ["read"]


@pytest.mark.parametrize("auth", [None, "Bearer falsch", f"Basic {TOKEN}"])
def test_mcp_rejects_missing_or_wrong_token(base_url, auth):
    headers = dict(HEADERS)
    if auth:
        headers["Authorization"] = auth
    r = httpx.post(f"{base_url}/mcp", json=INIT, headers=headers)
    assert r.status_code == 401


def test_mcp_accepts_valid_token(base_url):
    r = httpx.post(f"{base_url}/mcp", json=INIT, headers={**HEADERS, "Authorization": f"Bearer {TOKEN}"})
    assert r.status_code == 200, r.text
    assert "paperless-mcp" in r.text
