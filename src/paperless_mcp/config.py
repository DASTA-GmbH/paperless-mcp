"""Konfiguration aus Umgebungsvariablen."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import StrEnum


class Permission(StrEnum):
    """Rechtestufen. Jede schaltet eine Gruppe von Tools frei."""

    READ = "read"
    """Suchen, Dokumente und Inhalte lesen, Stammdaten auflisten."""

    WRITE = "write"
    """Metadaten ändern (Titel, Tags, Korrespondent, Typ, Custom Fields, Notizen),
    Tags/Korrespondenten/Dokumenttypen anlegen, Bulk-Änderungen."""

    UPLOAD = "upload"
    """Neue Dokumente hochladen."""

    DELETE = "delete"
    """Dokumente und Notizen löschen."""


ALL_PERMISSIONS = frozenset(Permission)


class ConfigError(ValueError):
    pass


def parse_permissions(raw: str | None) -> frozenset[Permission]:
    """Parst z. B. "read,write". Leer oder nicht gesetzt ergibt nur "read".

    "all" schaltet alles frei. "read" ist immer enthalten, weil Schreib-Tools
    Lese-Zugriffe (z. B. Namensauflösung) voraussetzen.
    """
    if raw is None or not raw.strip():
        return frozenset({Permission.READ})
    tokens = {t.strip().lower() for t in raw.replace(";", ",").split(",") if t.strip()}
    if "all" in tokens:
        return ALL_PERMISSIONS
    perms: set[Permission] = {Permission.READ}
    for token in tokens:
        try:
            perms.add(Permission(token))
        except ValueError:
            valid = ", ".join(p.value for p in Permission)
            raise ConfigError(
                f"Unbekannte Berechtigung '{token}' in PAPERLESS_MCP_PERMISSIONS. Erlaubt: {valid}, all"
            ) from None
    return frozenset(perms)


def _bool(raw: str | None, default: bool = False) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on", "ja"}


def _int(name: str, raw: str | None, default: int) -> int:
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name} muss eine ganze Zahl sein, ist aber '{raw}'") from None


@dataclass(frozen=True)
class Settings:
    paperless_url: str
    paperless_token: str
    permissions: frozenset[Permission] = field(default_factory=lambda: frozenset({Permission.READ}))
    api_version: int | None = None
    """None = beim ersten Request automatisch die höchste vom Server unterstützte Version nehmen."""

    auth_token: str | None = None
    """Bearer-Token, das Clients am MCP-Endpunkt mitschicken müssen."""

    transport: str = "http"
    """"http" (Streamable HTTP, Standard) oder "stdio" (Start als Unterprozess eines Clients)."""

    host: str = "0.0.0.0"
    port: int = 8000
    path: str = "/mcp"
    allowed_hosts: tuple[str, ...] = ()
    max_upload_mb: int = 50
    max_bulk_documents: int = 200
    timeout_seconds: float = 60.0
    verify_tls: bool = True
    log_level: str = "INFO"

    def has(self, perm: Permission) -> bool:
        return perm in self.permissions

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = dict(os.environ if env is None else env)

        url = (e.get("PAPERLESS_URL") or "").strip().rstrip("/")
        if not url:
            raise ConfigError("PAPERLESS_URL fehlt (z. B. http://paperless:8000)")
        token = (e.get("PAPERLESS_TOKEN") or "").strip()
        if not token:
            raise ConfigError("PAPERLESS_TOKEN fehlt (API-Token aus Paperless → Mein Profil)")

        transport = (e.get("MCP_TRANSPORT") or "http").strip().lower()
        if transport == "streamable-http":
            transport = "http"
        if transport not in {"http", "stdio"}:
            raise ConfigError(f"MCP_TRANSPORT muss 'http' oder 'stdio' sein, ist aber '{transport}'")

        auth_token = (e.get("MCP_AUTH_TOKEN") or "").strip() or None
        if transport == "stdio":
            # Bei stdio gibt es keinen Netzwerk-Endpunkt: Der Client startet den Prozess selbst.
            auth_token = None
        elif auth_token is None and not _bool(e.get("MCP_ALLOW_NO_AUTH")):
            raise ConfigError(
                "MCP_AUTH_TOKEN fehlt. Setze ein langes zufälliges Token "
                "(z. B. `openssl rand -hex 32`) oder – nur zum Testen – MCP_ALLOW_NO_AUTH=true."
            )
        if auth_token is not None and len(auth_token) < 24:
            raise ConfigError("MCP_AUTH_TOKEN ist zu kurz (mindestens 24 Zeichen).")

        api_raw = (e.get("PAPERLESS_API_VERSION") or "").strip().lower()
        api_version = None if api_raw in {"", "auto"} else _int("PAPERLESS_API_VERSION", api_raw, 0)

        path = (e.get("MCP_PATH") or "/mcp").strip()
        if not path.startswith("/"):
            path = "/" + path

        allowed_hosts = tuple(h.strip() for h in (e.get("MCP_ALLOWED_HOSTS") or "").split(",") if h.strip())

        return cls(
            paperless_url=url,
            paperless_token=token,
            permissions=parse_permissions(e.get("PAPERLESS_MCP_PERMISSIONS")),
            api_version=api_version,
            auth_token=auth_token,
            transport=transport,
            host=(e.get("MCP_HOST") or "0.0.0.0").strip(),
            port=_int("MCP_PORT", e.get("MCP_PORT"), 8000),
            path=path,
            allowed_hosts=allowed_hosts,
            max_upload_mb=_int("MCP_MAX_UPLOAD_MB", e.get("MCP_MAX_UPLOAD_MB"), 50),
            max_bulk_documents=_int("MCP_MAX_BULK_DOCUMENTS", e.get("MCP_MAX_BULK_DOCUMENTS"), 200),
            timeout_seconds=float(_int("PAPERLESS_TIMEOUT", e.get("PAPERLESS_TIMEOUT"), 60)),
            verify_tls=_bool(e.get("PAPERLESS_VERIFY_TLS"), default=True),
            log_level=(e.get("MCP_LOG_LEVEL") or "INFO").strip().upper(),
        )
