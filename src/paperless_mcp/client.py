"""Schlanker async-Client für die Paperless-ngx REST-API."""

from __future__ import annotations

import logging
import time
from typing import Any

import anyio
import httpx

from .config import Settings

log = logging.getLogger(__name__)

# Version, die genutzt wird, wenn der Server keine X-Api-Version meldet.
FALLBACK_API_VERSION = 7
LOOKUP_TTL_SECONDS = 300

LOOKUP_ENDPOINTS = {
    "tags": "tags",
    "correspondents": "correspondents",
    "document_types": "document_types",
    "storage_paths": "storage_paths",
    "custom_fields": "custom_fields",
}


class PaperlessError(Exception):
    """Fehler von Paperless, mit einer für das Modell lesbaren Meldung."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _error_message(resp: httpx.Response) -> str:
    try:
        body: Any = resp.json()
    except ValueError:
        body = resp.text[:500]
    if resp.status_code == 401:
        return "Paperless lehnt das API-Token ab (401). PAPERLESS_TOKEN prüfen."
    if resp.status_code == 403:
        return f"Keine Berechtigung in Paperless für diese Aktion (403): {body}"
    if resp.status_code == 404:
        return "Nicht gefunden (404)."
    return f"Paperless-Fehler {resp.status_code}: {body}"


class PaperlessClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._transport = transport
        self._http: httpx.AsyncClient | None = None
        self._api_version: int | None = settings.api_version
        self._version_lock = anyio.Lock()
        self._lookup_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}

    # ------------------------------------------------------------------ basics

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                base_url=self.settings.paperless_url,
                headers={"Authorization": f"Token {self.settings.paperless_token}"},
                timeout=self.settings.timeout_seconds,
                verify=self.settings.verify_tls,
                transport=self._transport,
                follow_redirects=True,
            )
        return self._http

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    async def api_version(self) -> int:
        if self._api_version is not None:
            return self._api_version
        async with self._version_lock:
            if self._api_version is None:
                resp = await self._client().get("/api/", headers={"Accept": "application/json"})
                if resp.status_code >= 400:
                    raise PaperlessError(_error_message(resp), resp.status_code)
                raw = resp.headers.get("X-Api-Version")
                try:
                    self._api_version = int(raw) if raw else FALLBACK_API_VERSION
                except ValueError:
                    self._api_version = FALLBACK_API_VERSION
                log.info("Paperless API-Version %s (Server meldet %s)", self._api_version, raw)
        return self._api_version  # type: ignore[return-value]

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        version = await self.api_version()
        headers = {"Accept": f"application/json; version={version}", **kwargs.pop("headers", {})}
        try:
            resp = await self._client().request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise PaperlessError(f"Paperless nicht erreichbar ({self.settings.paperless_url}): {exc}") from exc
        if resp.status_code >= 400:
            raise PaperlessError(_error_message(resp), resp.status_code)
        if resp.status_code == 204 or not resp.content:
            return None
        ctype = resp.headers.get("content-type", "")
        if "json" in ctype:
            return resp.json()
        return resp.text

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self.request("GET", path, params=_clean(params))

    async def post(self, path: str, json: Any = None, **kwargs: Any) -> Any:
        return await self.request("POST", path, json=json, **kwargs)

    async def patch(self, path: str, json: Any) -> Any:
        return await self.request("PATCH", path, json=json)

    async def delete(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return await self.request("DELETE", path, params=_clean(params))

    async def get_all(self, path: str, params: dict[str, Any] | None = None, limit: int = 5000) -> list[dict[str, Any]]:
        """Folgt der Paginierung bis `limit` Einträge."""
        params = {**(params or {}), "page_size": 250, "page": 1}
        out: list[dict[str, Any]] = []
        while True:
            data = await self.get(path, params)
            out.extend(data.get("results", []))
            if not data.get("next") or len(out) >= limit:
                return out[:limit]
            params["page"] += 1

    # ----------------------------------------------------------------- lookups

    async def lookup(self, kind: str, *, refresh: bool = False) -> list[dict[str, Any]]:
        """Liste aller Tags/Korrespondenten/... mit kurzem Cache."""
        now = time.monotonic()
        cached = self._lookup_cache.get(kind)
        if cached and not refresh and now - cached[0] < LOOKUP_TTL_SECONDS:
            return cached[1]
        items = await self.get_all(f"/api/{LOOKUP_ENDPOINTS[kind]}/")
        self._lookup_cache[kind] = (now, items)
        return items

    def invalidate(self, kind: str | None = None) -> None:
        if kind is None:
            self._lookup_cache.clear()
        else:
            self._lookup_cache.pop(kind, None)

    async def names(self, kind: str) -> dict[int, str]:
        return {i["id"]: i["name"] for i in await self.lookup(kind)}

    async def resolve(self, kind: str, value: int | str) -> int:
        """Name oder ID → ID. Namen werden ohne Groß-/Kleinschreibung verglichen."""
        if isinstance(value, int):
            return value
        text = str(value).strip()
        if text.isdigit():
            return int(text)
        items = await self.lookup(kind)
        exact = [i for i in items if i["name"].casefold() == text.casefold()]
        if not exact:
            items = await self.lookup(kind, refresh=True)
            exact = [i for i in items if i["name"].casefold() == text.casefold()]
        if len(exact) == 1:
            return exact[0]["id"]
        label = kind.replace("_", " ")
        if len(exact) > 1:
            ids = ", ".join(str(i["id"]) for i in exact)
            raise PaperlessError(f"'{text}' ist als {label} mehrdeutig (IDs {ids}). Bitte die ID angeben.")
        similar = [i["name"] for i in items if text.casefold() in i["name"].casefold()][:10]
        hint = f" Ähnliche: {', '.join(similar)}." if similar else ""
        raise PaperlessError(f"Kein {label}-Eintrag namens '{text}' gefunden.{hint}")

    async def resolve_many(self, kind: str, values: list[int | str] | None) -> list[int]:
        return [await self.resolve(kind, v) for v in values or []]


def _clean(params: dict[str, Any] | None) -> dict[str, Any] | None:
    if params is None:
        return None
    return {k: v for k, v in params.items() if v is not None and v != ""}
