# paperless-mcp

[![CI](https://github.com/DASTA-GmbH/paperless-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/DASTA-GmbH/paperless-mcp/actions/workflows/ci.yml)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![DASTA-GmbH/paperless-mcp MCP server](https://glama.ai/mcp/servers/DASTA-GmbH/paperless-mcp/badges/score.svg)](https://glama.ai/mcp/servers/DASTA-GmbH/paperless-mcp)

> **English summary:** An MCP server (Streamable HTTP) for [Paperless-ngx](https://docs.paperless-ngx.com/).
> It lets AI clients such as Claude search and read your document archive and, if you allow it,
> edit metadata, upload or delete documents. Permissions are configurable (read-only by default),
> blocked tools are not exposed to the client, and access requires a bearer token.
> Runs as a Docker container next to Paperless and is meant for use inside your own network;
> `paperless-mcp --stdio` starts it as a local stdio server instead.
> Image: `ghcr.io/dasta-gmbh/paperless-mcp` (amd64, arm64). Listed in the
> [official MCP Registry](https://registry.modelcontextprotocol.io/) as `io.github.DASTA-GmbH/paperless-mcp`
> and on [Glama](https://glama.ai/mcp/servers/DASTA-GmbH/paperless-mcp).
> Setup instructions below are in German.

### Which notice period does the A-17 amendment specify?

In an isolated test archive, prepare three fictional titles for the [A-17 document search exercise](https://www.dasta-gmbh.de/en/insights/rag-document-search/#nachtrag). Use `Contract A-17` (six months), `Amendment A-17` (three months) and `Contract B-17` (two months). Put the amended clause immediately after 1,500 characters of filler in the indexed text.

1. With `read` only, call `search_documents` with `{"title_contains":"-17"}`. Check the amendment’s ID and title with `get_document`. Its preview stops just before the clause.
2. Pass that `document_id` to `get_document_content` with `offset=1500` and `max_chars=200`. Quote the clause and cite the ID. Repeat with a separately prepared copy of the archive where the amendment says **one month**. Both the answer and the quote must change.
3. Start a fresh client session against a separate server configured with a Paperless user token that cannot read the amendment. Repeat the search and both direct ID calls. No restricted text should appear in results, previews, full text or citations.

MCP-Server für [Paperless-ngx](https://docs.paperless-ngx.com/). Damit kann ein KI-Client
wie Claude dein Dokumentenarchiv durchsuchen, lesen und – wenn du es erlaubst – Metadaten
pflegen, Dokumente hochladen oder löschen.

- **Transport:** Streamable HTTP, läuft als Docker-Container neben Paperless
- **Absicherung:** Bearer-Token (Pflicht), gedacht für den Betrieb **im Heimnetz**
- **Rechte:** konfigurierbar, Standard ist **nur lesen**. Gesperrte Tools werden dem Client gar nicht erst angeboten.

## Tools

| Recht | Tool | Zweck |
|---|---|---|
| `read` | `search_documents` | Volltextsuche und Filter (Tags, Korrespondent, Typ, Datum, ASN …) |
| | `get_document` | Metadaten inkl. Custom Fields und Textvorschau |
| | `get_document_content` | Volltext, bei langen Dokumenten seitenweise (`offset`, `max_chars`) |
| | `list_metadata` | Tags, Korrespondenten, Dokumenttypen, Speicherpfade, Custom Fields |
| | `get_notes` | Notizen eines Dokuments |
| | `find_similar_documents` | Inhaltlich ähnliche Dokumente |
| | `get_suggestions` | Zuordnungsvorschläge von Paperless |
| | `get_task_status` | Verarbeitungsstatus (z. B. nach Upload) |
| | `get_statistics` | Überblick über das Archiv |
| `write` | `update_document` | Titel, Datum, Korrespondent, Typ, Speicherpfad, ASN, Tags, Custom Fields |
| | `bulk_update_documents` | Tags/Korrespondent/Typ/Speicherpfad für viele Dokumente |
| | `create_metadata_item` | Tag, Korrespondent oder Dokumenttyp anlegen |
| | `add_note` | Notiz hinzufügen |
| `upload` | `upload_document` | Datei hochladen (Base64) |
| `delete` | `delete_documents` | Dokumente löschen (in den Papierkorb; erfordert `confirm=true`) |
| | `delete_note` | Notiz löschen |

Tags, Korrespondenten usw. können überall **per Name** (Groß-/Kleinschreibung egal) oder per ID
angegeben werden. Bei Auswahl-Custom-Fields reicht der Optionstext („Bezahlt“).
Lese-Tools sind als `readOnly`, Lösch-Tools als `destructive` markiert, damit Clients
vor dem Ausführen nachfragen können.

### Welche Kündigungsfrist steht im Nachtrag zu A-17?

Bereite für den [Vertragstest mit Nachtrag](https://www.dasta-gmbh.de/wissen/rag-dokumentensuche/#nachtrag) drei fiktive Dokumente in einem isolierten Testarchiv vor. Nenne sie `Vertrag A-17` (sechs Monate), `Nachtrag A-17` (drei Monate) und `Vertrag B-17` (zwei Monate). Setze die geänderte Klausel im indexierten Text direkt hinter 1.500 Zeichen Fülltext.

1. Beschränke die Rechte auf `read`. Rufe `search_documents` mit `{"title_contains":"-17"}` auf. Prüfe ID und Titel des Nachtrags mit `get_document`. Die Vorschau endet vor der Klausel.
2. Übergib diese `document_id` an `get_document_content` mit `offset=1500` und `max_chars=200`. Zitiere die Klausel mit Dokument-ID. Wiederhole die Suche in einer vorbereiteten Archivkopie, in der die Frist im Nachtrag **einen Monat** beträgt. Antwort und Zitat müssen sich ändern.
3. Verbinde eine frische Clientsitzung mit einem zweiten Server, dessen `PAPERLESS_TOKEN` zu einem Benutzer ohne Leserecht für den Nachtrag gehört. Wiederhole die Suche und beide direkten ID-Abrufe. Weder Treffer noch Vorschau, Volltext oder Zitat dürfen den gesperrten Text enthalten.

## Einrichtung

### 1. Paperless-Benutzer und Token

Empfohlen ist ein eigener Paperless-Benutzer (z. B. `mcp`), der nur die Rechte bekommt,
die der MCP haben soll. Für den Start reicht **Ansehen** auf Dokumente, Tags,
Korrespondenten, Dokumenttypen, Speicherpfade, Custom Fields, Notizen und Tasks.
So greift die Rechtebeschränkung doppelt: im MCP und in Paperless selbst.

Das Token findest du als dieser Benutzer unter **Mein Profil → API-Auth-Token**.

### 2. Konfiguration

```bash
cp .env.example .env.mcp
openssl rand -hex 32   # → MCP_AUTH_TOKEN
```

Trage `PAPERLESS_TOKEN` und `MCP_AUTH_TOKEN` in `.env.mcp` ein. Wichtige Variablen:

| Variable | Standard | Bedeutung |
|---|---|---|
| `PAPERLESS_URL` | – | Paperless-URL aus Sicht des Containers |
| `PAPERLESS_TOKEN` | – | API-Token |
| `PAPERLESS_MCP_PERMISSIONS` | `read` | `read`, `write`, `upload`, `delete` kommagetrennt oder `all` |
| `MCP_AUTH_TOKEN` | – | Bearer-Token für Clients (min. 24 Zeichen) |
| `PAPERLESS_API_VERSION` | `auto` | API-Version; `auto` nimmt die höchste, die der Server meldet |
| `MCP_PORT` / `MCP_PATH` | `8000` / `/mcp` | Port und Pfad des Endpunkts |
| `MCP_TRANSPORT` | `http` | `http` oder `stdio` (wie `--stdio`); bei stdio entfällt `MCP_AUTH_TOKEN` |
| `MCP_ALLOWED_HOSTS` | leer | Optionaler DNS-Rebinding-Schutz, z. B. `nas.local:8765` |
| `MCP_MAX_UPLOAD_MB` | `50` | Maximale Dateigröße beim Upload |
| `MCP_MAX_BULK_DOCUMENTS` | `200` | Maximale Dokumente pro Bulk-/Lösch-Aufruf |

Rechte erweitern heißt: `PAPERLESS_MCP_PERMISSIONS` ändern und den Container neu starten,
z. B. `read,write`, später `read,write,upload` oder `all`.

### 3. Start mit Docker Compose

Den Service aus [`docker-compose.example.yml`](docker-compose.example.yml) in deine
Paperless-Compose-Datei übernehmen, dann:

```bash
docker compose up -d paperless-mcp
curl http://localhost:8765/health
# {"status":"ok","version":"0.1.2","permissions":["read"]}
```

Ohne Compose, mit dem fertigen Image (amd64 und arm64):

```bash
docker run -d --name paperless-mcp --env-file .env.mcp -p 8765:8000 ghcr.io/dasta-gmbh/paperless-mcp:latest
```

Oder selbst bauen:

```bash
docker build -t paperless-mcp .
docker run -d --name paperless-mcp --env-file .env.mcp -p 8765:8000 paperless-mcp
```

Der MCP-Endpunkt ist dann `http://<host>:8765/mcp`.

## Clients anbinden

**Claude Code**

```bash
claude mcp add --transport http paperless http://nas.local:8765/mcp \
  --header "Authorization: Bearer <MCP_AUTH_TOKEN>"
```

**Claude Desktop** (über die Brücke `mcp-remote`, in `claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "paperless": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "http://nas.local:8765/mcp",
               "--allow-http", "--header", "Authorization: Bearer ${PAPERLESS_MCP_TOKEN}"],
      "env": { "PAPERLESS_MCP_TOKEN": "<MCP_AUTH_TOKEN>" }
    }
  }
}
```

**Claude Desktop ohne HTTP** (stdio: Claude Desktop startet den Container selbst, kein Port und kein
Token nötig; `PAPERLESS_URL` muss aus dem Container erreichbar sein)

```json
{
  "mcpServers": {
    "paperless": {
      "command": "docker",
      "args": ["run", "-i", "--rm",
               "-e", "PAPERLESS_URL=http://nas.local:8000", "-e", "PAPERLESS_TOKEN",
               "ghcr.io/dasta-gmbh/paperless-mcp:latest", "paperless-mcp", "--stdio"],
      "env": { "PAPERLESS_TOKEN": "<PAPERLESS_TOKEN>" }
    }
  }
}
```

**Andere Clients:** Streamable HTTP an `http://<host>:8765/mcp` mit dem Header
`Authorization: Bearer <MCP_AUTH_TOKEN>`.

## Sicherheit

- Den Port **nicht** per Portweiterleitung ins Internet freigeben. Für Zugriff von unterwegs
  besser VPN (WireGuard, Tailscale) nutzen.
- Das Token ist ein Generalschlüssel für die freigeschalteten Rechte – wie ein Passwort behandeln.
- `/health` ist ohne Token erreichbar und verrät nur Version und Rechte.
- Gelöschte Dokumente landen im Paperless-Papierkorb und lassen sich bis zum automatischen
  Leeren (`PAPERLESS_EMPTY_TRASH_DELAY`, Standard 30 Tage) wiederherstellen.

## Entwicklung

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

Die Tests laufen gegen eine nachgebaute Paperless-API (`tests/fake_paperless.py`), es wird
keine echte Instanz gebraucht. Lokal starten:

```bash
PAPERLESS_URL=http://localhost:8000 PAPERLESS_TOKEN=… MCP_AUTH_TOKEN=… paperless-mcp
```

## Neue Version veröffentlichen

Version in `pyproject.toml` anheben, committen und einen passenden Tag pushen:

```bash
git tag v0.1.1 && git push origin v0.1.1
```

Der Workflow [`release.yml`](.github/workflows/release.yml) baut dann das Image, legt es unter
`ghcr.io/dasta-gmbh/paperless-mcp` ab und trägt die Version in der
[offiziellen MCP Registry](https://registry.modelcontextprotocol.io/) ein.

## Lizenz

Apache License 2.0 – siehe [LICENSE](LICENSE).

---

Entwickelt und gepflegt von der [DASTA GmbH](https://www.dasta-gmbh.de/) aus Mannheim –
KI-Software, lokale KI und Automatisierung für Unternehmen mit sensiblen Daten.
