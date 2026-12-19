"""Minimaler Fake der Paperless-API für Tests (httpx.MockTransport)."""

from __future__ import annotations

import json
import re
from typing import Any

import httpx


class FakePaperless:
    def __init__(self, api_version: int = 9):
        self.api_version = api_version
        self.requests: list[httpx.Request] = []
        self.tags = [
            {"id": 1, "name": "Rechnung", "color": "#ff0000", "document_count": 2, "is_inbox_tag": False},
            {"id": 2, "name": "Steuer", "color": "#00ff00", "document_count": 1, "is_inbox_tag": False},
            {"id": 3, "name": "Posteingang", "color": "#0000ff", "document_count": 0, "is_inbox_tag": True},
        ]
        self.correspondents = [{"id": 10, "name": "Stadtwerke Mannheim", "document_count": 1}]
        self.document_types = [{"id": 20, "name": "Rechnung", "document_count": 1}]
        self.storage_paths: list[dict[str, Any]] = []
        self.custom_fields = [
            {"id": 30, "name": "Betrag", "data_type": "monetary", "extra_data": {}},
            {
                "id": 31,
                "name": "Status",
                "data_type": "select",
                "extra_data": {
                    "select_options": [{"id": "opt-a", "label": "Offen"}, {"id": "opt-b", "label": "Bezahlt"}]
                },
            },
        ]
        self.documents = {
            100: {
                "id": 100,
                "title": "Stromrechnung 2025",
                "created": "2025-03-01",
                "correspondent": 10,
                "document_type": 20,
                "storage_path": None,
                "tags": [1],
                "archive_serial_number": 42,
                "page_count": 2,
                "content": "A" * 30_000,
                "custom_fields": [{"field": 31, "value": "opt-a"}],
                "notes": [],
                "original_file_name": "strom.pdf",
            }
        }
        self.notes: dict[int, list[dict[str, Any]]] = {
            100: [{"id": 1, "note": "geprüft", "created": "2025-03-02", "user": {"username": "michael"}}]
        }
        self.bulk_calls: list[dict[str, Any]] = []
        self.uploads: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _json(self, data: Any, status: int = 200) -> httpx.Response:
        return httpx.Response(status, json=data, headers={"X-Api-Version": str(self.api_version)})

    @staticmethod
    def _page(items: list[dict[str, Any]]) -> dict[str, Any]:
        return {"count": len(items), "next": None, "previous": None, "results": items}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("authorization") != "Token secret":
            return self._json({"detail": "Invalid token."}, 401)
        path = request.url.path
        q = request.url.params
        m = request.method

        if path == "/api/":
            return self._json({"documents": "..."})
        for kind in ("tags", "correspondents", "document_types", "storage_paths", "custom_fields"):
            if path == f"/api/{kind}/":
                items = getattr(self, kind)
                if m == "POST":
                    body = json.loads(request.content)
                    item = {"id": 900 + len(items), "document_count": 0, **body}
                    items.append(item)
                    return self._json(item, 201)
                return self._json(self._page(items))
        if path == "/api/documents/" and m == "GET":
            docs = list(self.documents.values())
            if "tags__id__all" in q:
                need = {int(x) for x in q["tags__id__all"].split(",")}
                docs = [d for d in docs if need <= set(d["tags"])]
            if "correspondent__id" in q:
                docs = [d for d in docs if d["correspondent"] == int(q["correspondent__id"])]
            if "more_like_id" in q:
                docs = [d for d in docs]
            if "query" in q:
                docs = [
                    {
                        **d,
                        "__search_hit__": {
                            "score": 0.91234,
                            "highlights": 'die <span class="match">Strom</span> kosten',
                        },
                    }
                    for d in docs
                ]
            return self._json(self._page(docs))
        if path == "/api/documents/bulk_edit/":
            self.bulk_calls.append(json.loads(request.content))
            return self._json({"result": "OK"})
        if path == "/api/documents/post_document/":
            self.uploads.append(request)
            return self._json("4f0c1b7e-1111-2222-3333-444455556666")
        if path == "/api/tasks/":
            return self._json(
                [
                    {
                        "task_id": q["task_id"],
                        "status": "SUCCESS",
                        "task_file_name": "x.pdf",
                        "related_document": "101",
                        "result": "Success",
                    }
                ]
            )
        if path == "/api/statistics/":
            return self._json({"documents_total": len(self.documents), "documents_inbox": 0})

        mm = re.fullmatch(r"/api/documents/(\d+)/(notes/|suggestions/)?", path)
        if mm:
            doc_id = int(mm.group(1))
            if doc_id not in self.documents:
                return self._json({"detail": "Not found."}, 404)
            sub = mm.group(2)
            if sub == "notes/":
                if m == "POST":
                    note = json.loads(request.content)["note"]
                    self.notes.setdefault(doc_id, []).append({"id": 2, "note": note})
                if m == "DELETE":
                    self.notes[doc_id] = [n for n in self.notes[doc_id] if n["id"] != int(q["id"])]
                return self._json(self.notes.get(doc_id, []))
            if sub == "suggestions/":
                return self._json(
                    {
                        "tags": [2],
                        "correspondents": [10],
                        "document_types": [],
                        "storage_paths": [],
                        "dates": ["2025-03-01"],
                    }
                )
            if m == "PATCH":
                self.documents[doc_id].update(json.loads(request.content))
            return self._json(self.documents[doc_id])
        return self._json({"detail": f"unhandled {m} {path}"}, 404)
