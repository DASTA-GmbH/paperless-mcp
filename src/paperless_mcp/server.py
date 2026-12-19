"""MCP-Server mit Tools für Paperless-ngx.

Tools werden nur registriert, wenn die zugehörige Berechtigung in
PAPERLESS_MCP_PERMISSIONS freigeschaltet ist – der Client sieht gesperrte
Tools also gar nicht erst.
"""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from . import __version__
from .client import PaperlessClient, PaperlessError
from .config import Permission, Settings

MetadataKind = Literal["tags", "correspondents", "document_types", "storage_paths", "custom_fields"]
ClearableField = Literal["correspondent", "document_type", "storage_path", "archive_serial_number"]
NameOrId = int | str

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
UPDATE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
CREATE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False)

_HIGHLIGHT = re.compile(r'<span class="match">(.*?)</span>', re.DOTALL)
_TAG = re.compile(r"<[^>]+>")

INSTRUCTIONS = """\
Zugriff auf ein Paperless-ngx-Dokumentenarchiv.

- Zum Finden von Dokumenten `search_documents` nutzen: `query` ist eine Volltextsuche
  (Whoosh-Syntax, z. B. `rechnung AND 2025`, `"exakte phrase"`, `tag:steuer`), die übrigen
  Parameter sind exakte Filter. Beides lässt sich kombinieren.
- Tags, Korrespondenten, Dokumenttypen, Speicherpfade und Custom Fields können überall per
  Name (Groß-/Kleinschreibung egal) oder per ID angegeben werden. `list_metadata` zeigt,
  was existiert.
- Lange Dokumente mit `get_document_content` stückweise lesen (offset / max_chars).
- Jedes Ergebnis enthält eine `url`, unter der der Nutzer das Dokument in Paperless öffnen kann.
"""


def build_server(settings: Settings, client: PaperlessClient | None = None) -> MCPServer:
    pc = client or PaperlessClient(settings)
    perms = ", ".join(sorted(p.value for p in settings.permissions))
    mcp = MCPServer(
        name="paperless-mcp",
        title="Paperless-ngx",
        version=__version__,
        instructions=INSTRUCTIONS + f"\nFreigeschaltete Rechte: {perms}.\n",
    )

    def doc_url(doc_id: int) -> str:
        return f"{settings.paperless_url}/documents/{doc_id}/details"

    async def name_maps() -> dict[str, dict[int, str]]:
        return {
            "tags": await pc.names("tags"),
            "correspondents": await pc.names("correspondents"),
            "document_types": await pc.names("document_types"),
            "storage_paths": await pc.names("storage_paths"),
        }

    def summarize(doc: dict[str, Any], maps: dict[str, dict[int, str]]) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": doc["id"],
            "title": doc.get("title"),
            "created": str(doc.get("created") or doc.get("created_date") or "")[:10] or None,
            "correspondent": maps["correspondents"].get(doc.get("correspondent")),
            "document_type": maps["document_types"].get(doc.get("document_type")),
            "storage_path": maps["storage_paths"].get(doc.get("storage_path")),
            "tags": [maps["tags"].get(t, f"#{t}") for t in doc.get("tags") or []],
            "archive_serial_number": doc.get("archive_serial_number"),
            "page_count": doc.get("page_count"),
            "url": doc_url(doc["id"]),
        }
        hit = doc.get("__search_hit__")
        if hit:
            text = _HIGHLIGHT.sub(r"**\1**", hit.get("highlights") or "")
            out["match"] = _TAG.sub("", text).strip() or None
            out["score"] = round(hit["score"], 3) if hit.get("score") is not None else None
        return {k: v for k, v in out.items() if v not in (None, [], "")}

    async def custom_field_defs() -> dict[int, dict[str, Any]]:
        return {f["id"]: f for f in await pc.lookup("custom_fields")}

    def render_cf_value(definition: dict[str, Any] | None, value: Any) -> Any:
        if definition and definition.get("data_type") == "select" and value is not None:
            options = (definition.get("extra_data") or {}).get("select_options") or []
            for idx, opt in enumerate(options):
                if isinstance(opt, dict) and opt.get("id") == value:
                    return opt.get("label")
                if isinstance(opt, str) and idx == value:
                    return opt
        return value

    async def encode_cf_value(field_id: int, value: Any) -> Any:
        definition = (await custom_field_defs()).get(field_id)
        if definition and definition.get("data_type") == "select" and isinstance(value, str):
            options = (definition.get("extra_data") or {}).get("select_options") or []
            for idx, opt in enumerate(options):
                label = opt.get("label") if isinstance(opt, dict) else opt
                if isinstance(label, str) and label.casefold() == value.casefold():
                    return opt.get("id") if isinstance(opt, dict) else idx
            labels = [o.get("label") if isinstance(o, dict) else o for o in options]
            raise ToolError(f"'{value}' ist keine Option von '{definition['name']}'. Optionen: {labels}")
        return value

    def fail(exc: PaperlessError) -> ToolError:
        return ToolError(str(exc))

    async def fetch_doc(document_id: int) -> dict[str, Any]:
        try:
            return await pc.get(f"/api/documents/{document_id}/")
        except PaperlessError as exc:
            if exc.status_code == 404:
                raise ToolError(f"Dokument {document_id} existiert nicht.") from exc
            raise fail(exc) from exc

    # ================================================================== READ

    @mcp.tool(title="Dokumente suchen", annotations=READ)
    async def search_documents(
        query: str | None = None,
        title_contains: str | None = None,
        tags: list[NameOrId] | None = None,
        correspondent: NameOrId | None = None,
        document_type: NameOrId | None = None,
        storage_path: NameOrId | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        added_from: str | None = None,
        archive_serial_number: int | None = None,
        ordering: str | None = None,
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        """Sucht Dokumente per Volltext und/oder Filtern.

        Args:
            query: Volltextsuche über Inhalt, Titel, Tags usw. (Whoosh-Syntax). Ergebnisse
                sind nach Relevanz sortiert und enthalten eine Fundstelle (`match`).
            title_contains: Teilstring im Titel.
            tags: Dokument muss ALLE diese Tags haben (Namen oder IDs).
            correspondent: Korrespondent (Name oder ID).
            document_type: Dokumenttyp (Name oder ID).
            storage_path: Speicherpfad (Name oder ID).
            created_from: Ausstellungsdatum ab (YYYY-MM-DD, inklusive).
            created_to: Ausstellungsdatum bis (YYYY-MM-DD, inklusive).
            added_from: In Paperless hinzugefügt ab (YYYY-MM-DD).
            archive_serial_number: Exakte Archivnummer (ASN).
            ordering: Sortierfeld, z. B. "-created" (Standard ohne query), "title", "-added".
            page: Seite (ab 1).
            page_size: Treffer pro Seite (max. 100).
        """
        try:
            # Ab API v9 ist "created" ein reines Datumsfeld, davor ein Zeitstempel.
            created_key = "created" if await pc.api_version() >= 9 else "created__date"
            params: dict[str, Any] = {
                "query": query,
                "title__icontains": title_contains,
                f"{created_key}__gte": created_from,
                f"{created_key}__lte": created_to,
                "added__date__gte": added_from,
                "archive_serial_number": archive_serial_number,
                "page": max(page, 1),
                "page_size": min(max(page_size, 1), 100),
                "ordering": ordering or (None if query else "-created"),
                "truncate_content": "true",
            }
            if tags:
                params["tags__id__all"] = ",".join(map(str, await pc.resolve_many("tags", tags)))
            if correspondent is not None:
                params["correspondent__id"] = await pc.resolve("correspondents", correspondent)
            if document_type is not None:
                params["document_type__id"] = await pc.resolve("document_types", document_type)
            if storage_path is not None:
                params["storage_path__id"] = await pc.resolve("storage_paths", storage_path)
            data = await pc.get("/api/documents/", params)
            maps = await name_maps()
        except PaperlessError as exc:
            raise fail(exc) from exc
        results = [summarize(d, maps) for d in data.get("results", [])]
        return {
            "count": data.get("count", len(results)),
            "page": params["page"],
            "has_more": bool(data.get("next")),
            "results": results,
        }

    @mcp.tool(title="Dokument-Details", annotations=READ)
    async def get_document(document_id: int, include_content_preview: bool = True) -> dict[str, Any]:
        """Liefert alle Metadaten eines Dokuments: Titel, Datum, Korrespondent, Typ, Tags,
        Custom Fields, Notizen-Anzahl, Dateinamen und optional die ersten 1.500 Zeichen Text.
        """
        doc = await fetch_doc(document_id)
        try:
            maps = await name_maps()
            defs = await custom_field_defs()
        except PaperlessError as exc:
            raise fail(exc) from exc
        out = summarize(doc, maps)
        out["custom_fields"] = {
            (defs.get(cf["field"]) or {}).get("name", f"#{cf['field']}"): render_cf_value(
                defs.get(cf["field"]), cf.get("value")
            )
            for cf in doc.get("custom_fields") or []
        }
        out["added"] = doc.get("added")
        out["modified"] = doc.get("modified")
        out["original_file_name"] = doc.get("original_file_name")
        out["notes_count"] = len(doc.get("notes") or [])
        content = doc.get("content") or ""
        out["content_length"] = len(content)
        if include_content_preview:
            out["content_preview"] = content[:1500]
        return out

    @mcp.tool(title="Dokumenttext lesen", annotations=READ)
    async def get_document_content(document_id: int, offset: int = 0, max_chars: int = 20000) -> dict[str, Any]:
        """Liefert den OCR-/Volltext eines Dokuments, bei langen Dokumenten stückweise.

        Args:
            document_id: Dokument-ID.
            offset: Startposition im Text (Zeichen).
            max_chars: Maximale Länge des Ausschnitts (max. 100.000).
        """
        doc = await fetch_doc(document_id)
        content = doc.get("content") or ""
        offset = max(offset, 0)
        end = offset + min(max(max_chars, 1), 100_000)
        return {
            "id": document_id,
            "title": doc.get("title"),
            "total_length": len(content),
            "offset": offset,
            "next_offset": end if end < len(content) else None,
            "content": content[offset:end],
        }

    @mcp.tool(title="Stammdaten auflisten", annotations=READ)
    async def list_metadata(kind: MetadataKind, name_contains: str | None = None) -> list[dict[str, Any]]:
        """Listet Tags, Korrespondenten, Dokumenttypen, Speicherpfade oder Custom Fields
        mit ID und Anzahl zugeordneter Dokumente.
        """
        try:
            items = await pc.lookup(kind, refresh=True)
        except PaperlessError as exc:
            raise fail(exc) from exc
        if name_contains:
            items = [i for i in items if name_contains.casefold() in i["name"].casefold()]
        out = []
        for i in items:
            row: dict[str, Any] = {"id": i["id"], "name": i["name"]}
            if "document_count" in i:
                row["document_count"] = i["document_count"]
            if kind == "tags":
                row["color"] = i.get("color")
                if i.get("is_inbox_tag"):
                    row["is_inbox_tag"] = True
            if kind == "storage_paths":
                row["path"] = i.get("path")
            if kind == "custom_fields":
                row["data_type"] = i.get("data_type")
                opts = (i.get("extra_data") or {}).get("select_options")
                if opts:
                    row["options"] = [o.get("label") if isinstance(o, dict) else o for o in opts]
            out.append(row)
        return out

    @mcp.tool(title="Notizen lesen", annotations=READ)
    async def get_notes(document_id: int) -> list[dict[str, Any]]:
        """Liefert die Notizen eines Dokuments (ID, Text, Datum, Autor)."""
        try:
            notes = await pc.get(f"/api/documents/{document_id}/notes/")
        except PaperlessError as exc:
            raise fail(exc) from exc
        return [
            {
                "id": n["id"],
                "note": n.get("note"),
                "created": n.get("created"),
                "user": (n.get("user") or {}).get("username") if isinstance(n.get("user"), dict) else n.get("user"),
            }
            for n in notes or []
        ]

    @mcp.tool(title="Ähnliche Dokumente", annotations=READ)
    async def find_similar_documents(document_id: int, page_size: int = 10) -> list[dict[str, Any]]:
        """Findet inhaltlich ähnliche Dokumente (Paperless „More like this“)."""
        try:
            data = await pc.get(
                "/api/documents/",
                {"more_like_id": document_id, "page_size": min(max(page_size, 1), 50), "truncate_content": "true"},
            )
            maps = await name_maps()
        except PaperlessError as exc:
            raise fail(exc) from exc
        return [summarize(d, maps) for d in data.get("results", []) if d["id"] != document_id]

    @mcp.tool(title="Zuordnungs-Vorschläge", annotations=READ)
    async def get_suggestions(document_id: int) -> dict[str, Any]:
        """Zeigt, welche Tags, Korrespondenten, Dokumenttypen, Speicherpfade und Daten
        Paperless für dieses Dokument vorschlägt (aus den Zuordnungsregeln/dem Klassifikator).
        """
        try:
            s = await pc.get(f"/api/documents/{document_id}/suggestions/")
            maps = await name_maps()
        except PaperlessError as exc:
            raise fail(exc) from exc
        mapping = {
            "tags": "tags",
            "correspondents": "correspondents",
            "document_types": "document_types",
            "storage_paths": "storage_paths",
        }
        out: dict[str, Any] = {}
        for key, kind in mapping.items():
            ids = s.get(key) or []
            out[key] = [maps[kind].get(i, f"#{i}") for i in ids]
        if s.get("dates"):
            out["dates"] = s["dates"]
        return out

    @mcp.tool(title="Verarbeitungsstatus", annotations=READ)
    async def get_task_status(task_id: str) -> dict[str, Any]:
        """Status eines Paperless-Tasks, z. B. nach einem Upload. Liefert bei Erfolg die
        ID des neuen Dokuments (`document_id`).
        """
        try:
            tasks = await pc.get("/api/tasks/", {"task_id": task_id})
        except PaperlessError as exc:
            raise fail(exc) from exc
        if isinstance(tasks, dict):
            tasks = tasks.get("results", [])
        if not tasks:
            return {"task_id": task_id, "status": "UNKNOWN", "hint": "Task noch nicht registriert oder ID falsch."}
        t = tasks[0]
        out = {
            "task_id": task_id,
            "status": t.get("status"),
            "file": t.get("task_file_name"),
            "result": t.get("result"),
            "document_id": t.get("related_document"),
        }
        if out["document_id"]:
            out["url"] = doc_url(int(out["document_id"]))
        return {k: v for k, v in out.items() if v is not None}

    @mcp.tool(title="Archiv-Statistik", annotations=READ)
    async def get_statistics() -> dict[str, Any]:
        """Überblick über das Archiv: Anzahl Dokumente, Dokumente im Posteingang, Zeichen,
        Dateitypen.
        """
        try:
            return await pc.get("/api/statistics/")
        except PaperlessError as exc:
            raise fail(exc) from exc

    # ================================================================= WRITE

    if settings.has(Permission.WRITE):

        @mcp.tool(title="Dokument bearbeiten", annotations=UPDATE)
        async def update_document(
            document_id: int,
            title: str | None = None,
            created: str | None = None,
            correspondent: NameOrId | None = None,
            document_type: NameOrId | None = None,
            storage_path: NameOrId | None = None,
            archive_serial_number: int | None = None,
            add_tags: list[NameOrId] | None = None,
            remove_tags: list[NameOrId] | None = None,
            set_custom_fields: dict[str, Any] | None = None,
            remove_custom_fields: list[NameOrId] | None = None,
            clear: list[ClearableField] | None = None,
        ) -> dict[str, Any]:
            """Ändert Metadaten eines einzelnen Dokuments. Nur übergebene Felder werden geändert.

            Args:
                document_id: Dokument-ID.
                title: Neuer Titel.
                created: Neues Ausstellungsdatum (YYYY-MM-DD).
                correspondent: Korrespondent (Name oder ID).
                document_type: Dokumenttyp (Name oder ID).
                storage_path: Speicherpfad (Name oder ID).
                archive_serial_number: Archivnummer (ASN).
                add_tags: Tags hinzufügen (vorhandene bleiben).
                remove_tags: Tags entfernen.
                set_custom_fields: Custom Fields setzen, {Feldname oder ID: Wert}. Bei Auswahlfeldern
                    die Option als Text angeben, bei Geldbeträgen z. B. "EUR12.50".
                remove_custom_fields: Custom Fields vom Dokument entfernen.
                clear: Felder leeren, z. B. ["correspondent"].
            """
            doc = await fetch_doc(document_id)
            patch: dict[str, Any] = {}
            try:
                if title is not None:
                    patch["title"] = title
                if created is not None:
                    patch["created"] = created
                if correspondent is not None:
                    patch["correspondent"] = await pc.resolve("correspondents", correspondent)
                if document_type is not None:
                    patch["document_type"] = await pc.resolve("document_types", document_type)
                if storage_path is not None:
                    patch["storage_path"] = await pc.resolve("storage_paths", storage_path)
                if archive_serial_number is not None:
                    patch["archive_serial_number"] = archive_serial_number
                for f in clear or []:
                    patch[f] = None
                if add_tags or remove_tags:
                    tags = list(doc.get("tags") or [])
                    for t in await pc.resolve_many("tags", add_tags):
                        if t not in tags:
                            tags.append(t)
                    drop = set(await pc.resolve_many("tags", remove_tags))
                    patch["tags"] = [t for t in tags if t not in drop]
                if set_custom_fields or remove_custom_fields:
                    current = {cf["field"]: cf.get("value") for cf in doc.get("custom_fields") or []}
                    for key, value in (set_custom_fields or {}).items():
                        fid = await pc.resolve("custom_fields", key)
                        current[fid] = await encode_cf_value(fid, value)
                    for key in remove_custom_fields or []:
                        current.pop(await pc.resolve("custom_fields", key), None)
                    patch["custom_fields"] = [{"field": k, "value": v} for k, v in current.items()]
                if not patch:
                    raise ToolError("Keine Änderung angegeben.")
                updated = await pc.patch(f"/api/documents/{document_id}/", patch)
                maps = await name_maps()
            except PaperlessError as exc:
                raise fail(exc) from exc
            return {"updated_fields": sorted(patch), "document": summarize(updated, maps)}

        @mcp.tool(title="Mehrere Dokumente bearbeiten", annotations=UPDATE)
        async def bulk_update_documents(
            document_ids: list[int],
            add_tags: list[NameOrId] | None = None,
            remove_tags: list[NameOrId] | None = None,
            correspondent: NameOrId | None = None,
            document_type: NameOrId | None = None,
            storage_path: NameOrId | None = None,
            clear: list[Literal["correspondent", "document_type", "storage_path"]] | None = None,
        ) -> dict[str, Any]:
            """Ändert Tags, Korrespondent, Dokumenttyp oder Speicherpfad für viele Dokumente auf
            einmal (Paperless bulk_edit).
            """
            ids = sorted(set(document_ids))
            if not ids:
                raise ToolError("document_ids ist leer.")
            if len(ids) > settings.max_bulk_documents:
                raise ToolError(
                    f"Zu viele Dokumente ({len(ids)}). Erlaubt sind {settings.max_bulk_documents} pro Aufruf."
                )
            ops: list[tuple[str, dict[str, Any]]] = []
            try:
                if add_tags or remove_tags:
                    ops.append(
                        (
                            "modify_tags",
                            {
                                "add_tags": await pc.resolve_many("tags", add_tags),
                                "remove_tags": await pc.resolve_many("tags", remove_tags),
                            },
                        )
                    )
                for field, kind, value in (
                    ("correspondent", "correspondents", correspondent),
                    ("document_type", "document_types", document_type),
                    ("storage_path", "storage_paths", storage_path),
                ):
                    if value is not None:
                        ops.append((f"set_{field}", {field: await pc.resolve(kind, value)}))
                    elif field in (clear or []):
                        ops.append((f"set_{field}", {field: None}))
                if not ops:
                    raise ToolError("Keine Änderung angegeben.")
                for method, parameters in ops:
                    await pc.post(
                        "/api/documents/bulk_edit/",
                        {"documents": ids, "method": method, "parameters": parameters},
                    )
            except PaperlessError as exc:
                raise fail(exc) from exc
            return {"documents": len(ids), "operations": [m for m, _ in ops], "status": "ok"}

        @mcp.tool(title="Stammdaten anlegen", annotations=CREATE)
        async def create_metadata_item(
            kind: Literal["tags", "correspondents", "document_types"],
            name: str,
            color: str | None = None,
            is_inbox_tag: bool = False,
            auto_match: bool = True,
        ) -> dict[str, Any]:
            """Legt einen neuen Tag, Korrespondenten oder Dokumenttyp an.

            Args:
                kind: Art des Eintrags.
                name: Name.
                color: Nur Tags – Farbe als Hex, z. B. "#a6cee3".
                is_inbox_tag: Nur Tags – als Posteingangs-Tag markieren.
                auto_match: Paperless soll den Eintrag automatisch zuordnen lernen (Matching „Auto“).
            """
            existing = [i for i in await pc.lookup(kind, refresh=True) if i["name"].casefold() == name.casefold()]
            if existing:
                return {"id": existing[0]["id"], "name": existing[0]["name"], "created": False}
            body: dict[str, Any] = {"name": name, "matching_algorithm": 6 if auto_match else 0}
            if kind == "tags":
                if color:
                    body["color"] = color
                body["is_inbox_tag"] = is_inbox_tag
            try:
                item = await pc.post(f"/api/{kind}/", body)
            except PaperlessError as exc:
                raise fail(exc) from exc
            pc.invalidate(kind)
            return {"id": item["id"], "name": item["name"], "created": True}

        @mcp.tool(title="Notiz hinzufügen", annotations=CREATE)
        async def add_note(document_id: int, note: str) -> dict[str, Any]:
            """Fügt einem Dokument eine Notiz hinzu."""
            if not note.strip():
                raise ToolError("Die Notiz ist leer.")
            try:
                notes = await pc.post(f"/api/documents/{document_id}/notes/", {"note": note})
            except PaperlessError as exc:
                raise fail(exc) from exc
            return {"document_id": document_id, "notes_count": len(notes or []), "status": "ok"}

    # ================================================================ UPLOAD

    if settings.has(Permission.UPLOAD):

        @mcp.tool(title="Dokument hochladen", annotations=CREATE)
        async def upload_document(
            filename: str,
            content_base64: str,
            title: str | None = None,
            created: str | None = None,
            correspondent: NameOrId | None = None,
            document_type: NameOrId | None = None,
            storage_path: NameOrId | None = None,
            tags: list[NameOrId] | None = None,
            archive_serial_number: int | None = None,
        ) -> dict[str, Any]:
            """Lädt eine Datei (PDF, Bild, Office …) zur Verarbeitung in Paperless hoch.
            Die Verarbeitung läuft asynchron – mit `get_task_status` und der zurückgegebenen
            task_id lässt sich prüfen, wann das Dokument fertig ist.

            Args:
                filename: Dateiname inkl. Endung, z. B. "rechnung.pdf".
                content_base64: Dateiinhalt, Base64-kodiert.
            """
            try:
                data = base64.b64decode(content_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ToolError("content_base64 ist kein gültiges Base64.") from exc
            if not data:
                raise ToolError("Die Datei ist leer.")
            if len(data) > settings.max_upload_mb * 1024 * 1024:
                raise ToolError(f"Datei größer als {settings.max_upload_mb} MB.")
            form: dict[str, str | list[str]] = {}
            try:
                if title:
                    form["title"] = title
                if created:
                    form["created"] = created
                if correspondent is not None:
                    form["correspondent"] = str(await pc.resolve("correspondents", correspondent))
                if document_type is not None:
                    form["document_type"] = str(await pc.resolve("document_types", document_type))
                if storage_path is not None:
                    form["storage_path"] = str(await pc.resolve("storage_paths", storage_path))
                for t in await pc.resolve_many("tags", tags):
                    form.setdefault("tags", []).append(str(t))  # type: ignore[union-attr]
                if archive_serial_number is not None:
                    form["archive_serial_number"] = str(archive_serial_number)
                task_id = await pc.request(
                    "POST",
                    "/api/documents/post_document/",
                    data=form,
                    files={"document": (filename, data)},
                )
            except PaperlessError as exc:
                raise fail(exc) from exc
            if isinstance(task_id, str):
                task_id = task_id.strip().strip('"')
            return {"task_id": task_id, "status": "queued", "bytes": len(data)}

    # ================================================================ DELETE

    if settings.has(Permission.DELETE):

        @mcp.tool(title="Dokumente löschen", annotations=DESTRUCTIVE)
        async def delete_documents(document_ids: list[int], confirm: bool = False) -> dict[str, Any]:
            """Löscht Dokumente. Sie landen im Paperless-Papierkorb (sofern aktiviert) und
            können dort bis zum automatischen Leeren wiederhergestellt werden.

            Vorher dem Nutzer die betroffenen Dokumente nennen und nur mit `confirm=true`
            aufrufen, wenn er ausdrücklich zugestimmt hat.
            """
            ids = sorted(set(document_ids))
            if not ids:
                raise ToolError("document_ids ist leer.")
            if not confirm:
                raise ToolError("Nicht gelöscht: confirm=true fehlt. Erst die Zustimmung des Nutzers einholen.")
            if len(ids) > settings.max_bulk_documents:
                raise ToolError(f"Zu viele Dokumente ({len(ids)}), erlaubt sind {settings.max_bulk_documents}.")
            try:
                await pc.post("/api/documents/bulk_edit/", {"documents": ids, "method": "delete", "parameters": {}})
            except PaperlessError as exc:
                raise fail(exc) from exc
            return {"deleted": ids, "status": "ok"}

        @mcp.tool(title="Notiz löschen", annotations=DESTRUCTIVE)
        async def delete_note(document_id: int, note_id: int) -> dict[str, Any]:
            """Löscht eine Notiz eines Dokuments (IDs aus `get_notes`)."""
            try:
                await pc.delete(f"/api/documents/{document_id}/notes/", {"id": note_id})
            except PaperlessError as exc:
                raise fail(exc) from exc
            return {"document_id": document_id, "deleted_note": note_id, "status": "ok"}

    mcp.paperless_client = pc  # type: ignore[attr-defined]
    return mcp
