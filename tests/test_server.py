from __future__ import annotations

import base64
import json

import anyio
import pytest
from mcp import Client

from fake_paperless import FakePaperless
from paperless_mcp.client import PaperlessClient
from paperless_mcp.config import ConfigError, Permission, Settings, parse_permissions
from paperless_mcp.server import build_server

READ_TOOLS = {
    "search_documents",
    "get_document",
    "get_document_content",
    "list_metadata",
    "get_notes",
    "find_similar_documents",
    "get_suggestions",
    "get_task_status",
    "get_statistics",
}
WRITE_TOOLS = {"update_document", "bulk_update_documents", "create_metadata_item", "add_note"}


def make(perms: str = "", api_version: int = 9):
    fake = FakePaperless(api_version=api_version)
    settings = Settings(
        paperless_url="http://paperless:8000", paperless_token="secret", permissions=parse_permissions(perms)
    )
    server = build_server(settings, PaperlessClient(settings, transport=fake.transport()))
    return fake, server


def call(server, name: str, args: dict | None = None):
    async def run():
        async with Client(server) as c:
            return await c.call_tool(name, args or {})

    return anyio.run(run)


def payload(result) -> object:
    assert not result.is_error, result.content
    if result.structured_content is not None:
        sc = result.structured_content
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(result.content[0].text)


# ------------------------------------------------------------------ config


def test_default_is_read_only():
    assert parse_permissions(None) == {Permission.READ}
    assert parse_permissions("") == {Permission.READ}


def test_all_and_unknown_permissions():
    assert parse_permissions("all") == set(Permission)
    assert parse_permissions("write, delete") == {Permission.READ, Permission.WRITE, Permission.DELETE}
    with pytest.raises(ConfigError):
        parse_permissions("read,admin")


def test_auth_token_required():
    base = {"PAPERLESS_URL": "http://p", "PAPERLESS_TOKEN": "t"}
    with pytest.raises(ConfigError):
        Settings.from_env(base)
    with pytest.raises(ConfigError):
        Settings.from_env({**base, "MCP_AUTH_TOKEN": "kurz"})
    s = Settings.from_env({**base, "MCP_ALLOW_NO_AUTH": "true"})
    assert s.auth_token is None and s.permissions == {Permission.READ}


# ------------------------------------------------------------- tool exposure


@pytest.mark.parametrize(
    ("perms", "expected"),
    [
        ("", READ_TOOLS),
        ("write", READ_TOOLS | WRITE_TOOLS),
        ("upload", READ_TOOLS | {"upload_document"}),
        ("all", READ_TOOLS | WRITE_TOOLS | {"upload_document", "delete_documents", "delete_note"}),
    ],
)
def test_tools_follow_permissions(perms, expected):
    _, server = make(perms)

    async def run():
        async with Client(server) as c:
            return {t.name for t in (await c.list_tools()).tools}

    assert anyio.run(run) == expected


def test_read_tools_are_annotated_read_only():
    _, server = make("all")
    tools = anyio.run(server.list_tools)
    for t in tools:
        if t.name in READ_TOOLS:
            assert t.annotations.read_only_hint is True
        if t.name.startswith("delete"):
            assert t.annotations.destructive_hint is True


# -------------------------------------------------------------------- read


def test_search_resolves_names_and_formats_hits():
    fake, server = make()
    data = payload(
        call(
            server, "search_documents", {"query": "strom", "tags": ["rechnung"], "correspondent": "Stadtwerke Mannheim"}
        )
    )
    assert data["count"] == 1
    hit = data["results"][0]
    assert hit["tags"] == ["Rechnung"]
    assert hit["correspondent"] == "Stadtwerke Mannheim"
    assert hit["match"] == "die **Strom** kosten"
    assert hit["url"] == "http://paperless:8000/documents/100/details"
    sent = next(r for r in fake.requests if r.url.path == "/api/documents/")
    assert sent.url.params["tags__id__all"] == "1"
    assert sent.url.params["correspondent__id"] == "10"
    assert "version=9" in sent.headers["accept"]


def test_search_date_filter_depends_on_api_version():
    fake, server = make(api_version=7)
    payload(call(server, "search_documents", {"created_from": "2025-01-01"}))
    sent = next(r for r in fake.requests if r.url.path == "/api/documents/")
    assert sent.url.params["created__date__gte"] == "2025-01-01"

    fake, server = make(api_version=9)
    payload(call(server, "search_documents", {"created_from": "2025-01-01"}))
    sent = next(r for r in fake.requests if r.url.path == "/api/documents/")
    assert sent.url.params["created__gte"] == "2025-01-01"


def test_unknown_tag_gives_helpful_error():
    _, server = make()
    result = call(server, "search_documents", {"tags": ["Rechn"]})
    assert result.is_error
    assert "Ähnliche: Rechnung" in result.content[0].text


def test_get_document_renders_custom_fields():
    _, server = make()
    data = payload(call(server, "get_document", {"document_id": 100}))
    assert data["custom_fields"] == {"Status": "Offen"}
    assert data["content_length"] == 30_000
    assert len(data["content_preview"]) == 1500


def test_content_paging():
    _, server = make()
    first = payload(call(server, "get_document_content", {"document_id": 100, "max_chars": 20_000}))
    assert len(first["content"]) == 20_000 and first["next_offset"] == 20_000
    second = payload(call(server, "get_document_content", {"document_id": 100, "offset": 20_000}))
    assert len(second["content"]) == 10_000 and second["next_offset"] is None


def test_missing_document():
    _, server = make()
    result = call(server, "get_document", {"document_id": 999})
    assert result.is_error and "existiert nicht" in result.content[0].text


def test_suggestions_and_task_status():
    _, server = make()
    s = payload(call(server, "get_suggestions", {"document_id": 100}))
    assert s["tags"] == ["Steuer"] and s["correspondents"] == ["Stadtwerke Mannheim"]
    t = payload(call(server, "get_task_status", {"task_id": "abc"}))
    assert t["status"] == "SUCCESS" and t["document_id"] == "101"


# ------------------------------------------------------------------- write


def test_write_tools_absent_when_read_only():
    _, server = make()
    result = call(server, "update_document", {"document_id": 100, "title": "x"})
    assert result.is_error


def test_update_document_merges_tags_and_custom_fields():
    fake, server = make("write")
    data = payload(
        call(
            server,
            "update_document",
            {
                "document_id": 100,
                "title": "Strom 2025",
                "add_tags": ["Steuer", 1],
                "set_custom_fields": {"Status": "bezahlt", "Betrag": "EUR123.45"},
                "clear": ["archive_serial_number"],
            },
        )
    )
    doc = fake.documents[100]
    assert doc["title"] == "Strom 2025"
    assert doc["tags"] == [1, 2]
    assert {cf["field"]: cf["value"] for cf in doc["custom_fields"]} == {31: "opt-b", 30: "EUR123.45"}
    assert doc["archive_serial_number"] is None
    assert "tags" in data["updated_fields"]


def test_invalid_select_option():
    _, server = make("write")
    result = call(server, "update_document", {"document_id": 100, "set_custom_fields": {"Status": "Storniert"}})
    assert result.is_error and "Offen" in result.content[0].text


def test_bulk_update():
    fake, server = make("write")
    payload(
        call(
            server,
            "bulk_update_documents",
            {"document_ids": [100, 100], "add_tags": ["Steuer"], "clear": ["correspondent"]},
        )
    )
    assert fake.bulk_calls == [
        {"documents": [100], "method": "modify_tags", "parameters": {"add_tags": [2], "remove_tags": []}},
        {"documents": [100], "method": "set_correspondent", "parameters": {"correspondent": None}},
    ]


def test_create_metadata_is_idempotent_by_name():
    fake, server = make("write")
    existing = payload(call(server, "create_metadata_item", {"kind": "tags", "name": "steuer"}))
    assert existing == {"id": 2, "name": "Steuer", "created": False}
    new = payload(call(server, "create_metadata_item", {"kind": "tags", "name": "Versicherung"}))
    assert new["created"] is True
    assert fake.tags[-1]["matching_algorithm"] == 6


# ------------------------------------------------------------ upload/delete


def test_upload_document():
    fake, server = make("upload")
    content = base64.b64encode(b"%PDF-1.4 test").decode()
    data = payload(
        call(
            server, "upload_document", {"filename": "a.pdf", "content_base64": content, "tags": ["Rechnung", "Steuer"]}
        )
    )
    assert data["task_id"] == "4f0c1b7e-1111-2222-3333-444455556666"
    body = fake.uploads[0].read()
    assert b'name="document"; filename="a.pdf"' in body
    assert body.count(b'name="tags"') == 2
    assert fake.uploads[0].headers["content-length"]


def test_upload_rejects_bad_base64():
    _, server = make("upload")
    result = call(server, "upload_document", {"filename": "a.pdf", "content_base64": "%%%"})
    assert result.is_error


def test_delete_requires_confirm():
    fake, server = make("delete")
    result = call(server, "delete_documents", {"document_ids": [100]})
    assert result.is_error and not fake.bulk_calls
    payload(call(server, "delete_documents", {"document_ids": [100], "confirm": True}))
    assert fake.bulk_calls == [{"documents": [100], "method": "delete", "parameters": {}}]


def test_stdio_transport_needs_no_auth_token():
    base = {"PAPERLESS_URL": "http://p", "PAPERLESS_TOKEN": "t", "MCP_TRANSPORT": "stdio"}
    s = Settings.from_env(base)
    assert s.transport == "stdio" and s.auth_token is None
    # Ein gesetztes Token wird bei stdio ignoriert, es gibt keinen Netzwerk-Endpunkt.
    assert Settings.from_env({**base, "MCP_AUTH_TOKEN": "x" * 32}).auth_token is None
    with pytest.raises(ConfigError):
        Settings.from_env({**base, "MCP_TRANSPORT": "carrier-pigeon"})
    assert Settings.from_env({**base, "MCP_TRANSPORT": "streamable-http", "MCP_ALLOW_NO_AUTH": "1"}).transport == "http"
