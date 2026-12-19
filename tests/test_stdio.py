"""End-to-End über stdio: Prozess starten, MCP-Handshake und Tool-Liste."""

from __future__ import annotations

import json
import os
import subprocess
import sys


def _send(proc: subprocess.Popen, msg: dict) -> None:
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()


def _recv(proc: subprocess.Popen) -> dict:
    line = proc.stdout.readline()
    assert line, proc.stderr.read()
    return json.loads(line)


def test_stdio_handshake_and_tool_list():
    env = {
        **os.environ,
        "PAPERLESS_URL": "http://paperless.invalid:8000",
        "PAPERLESS_TOKEN": "dummy",
        "MCP_LOG_LEVEL": "WARNING",
    }
    env.pop("MCP_AUTH_TOKEN", None)
    proc = subprocess.Popen(
        [sys.executable, "-m", "paperless_mcp", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
        )
        init = _recv(proc)
        assert init["result"]["serverInfo"]["name"] == "paperless-mcp"
        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = {t["name"] for t in _recv(proc)["result"]["tools"]}
        assert "search_documents" in tools
        assert "delete_documents" not in tools  # Standard: nur lesen
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)
