"""Cliente de la Google Photos Picker API (vía oficial para leer fotos del usuario).

Flujo (ver docs/GOOGLE_PICKER.md):
  1. OAuth 2.0 con cliente de tipo "Aplicación de escritorio" y redirect
     loopback (http://127.0.0.1:<puerto>/oauth/callback).
  2. ``sessions.create`` → el usuario elige fotos en la web de Google Fotos.
  3. Polling de ``sessions.get`` hasta ``mediaItemsSet=true``.
  4. ``mediaItems.list`` (paginado) y descarga de cada foto con su bearer token.
  5. ``sessions.delete``.

Google sólo entrega los elementos elegidos en esa sesión (máx. 2000) y las
URLs de descarga caducan a los 60 minutos, por eso el servicio guarda una
copia local de las fotos importadas.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import webbrowser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlencode

import requests

from .. import BROWSER_UA

SCOPE = "https://www.googleapis.com/auth/photospicker.mediaitems.readonly"
AUTHORIZE_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
PICKER_API = "https://photospicker.googleapis.com/v1"

MAX_PICK_ITEMS = 2000
IMPORT_MAX_EDGE = 2560  # lado mayor de la copia local importada

_SIZE_SUFFIX_RE = re.compile(r"=[wh]\d+(?:-[a-z0-9]+)*$", re.IGNORECASE)


class PickerError(Exception):
    """Error genérico de la Picker API."""


class PickerAuthError(PickerError):
    """Falta autorización o Google la rechazó (hay que volver a conectar)."""


def parse_duration(value: Any, default: float = 5.0) -> float:
    """Convierte duraciones de la API ("5s", "3.5s") a segundos."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)s\s*", value)
        if m:
            return float(m.group(1))
    return default


def parse_rfc3339(value: Any) -> float | None:
    """Convierte un timestamp RFC 3339 a epoch en segundos."""
    if not isinstance(value, str) or not value:
        return None
    try:
        from datetime import datetime

        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def picker_photo_id(api_id: str) -> str:
    """ID interno seguro y estable para una foto del Picker."""
    return "pk_" + hashlib.sha1(api_id.encode("utf-8")).hexdigest()[:24]


def extension_for_mime(mime: str) -> str:
    mime = (mime or "").lower().split(";")[0].strip()
    return {
        "image/jpeg": "jpg",
        "image/jpg": "jpg",
        "image/png": "png",
        "image/webp": "webp",
        "image/heic": "heic",
        "image/heif": "heif",
        "image/gif": "gif",
    }.get(mime, "img")


class PickerClient:
    def __init__(
        self,
        client_id: str,
        client_secret: str,
        credentials_path: Path,
        redirect_uri: str = "http://127.0.0.1:8765/oauth/callback",
        session: requests.Session | None = None,
        clock: Callable[[], float] = time.time,
        opener: Callable[[str], Any] | None = None,
    ):
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.credentials_path = Path(credentials_path)
        self.redirect_uri = redirect_uri
        self._session = session or requests.Session()
        self._clock = clock
        self._open = opener if opener is not None else webbrowser.open
        self._creds: dict[str, Any] | None = None
        self._load_creds()

    # ------------------------------------------------------------ estado
    @property
    def has_client(self) -> bool:
        return bool(self.client_id and self.client_secret)

    @property
    def connected(self) -> bool:
        return bool(self._creds and self._creds.get("refresh_token"))

    @property
    def creds(self) -> dict[str, Any] | None:
        return dict(self._creds) if self._creds else None

    def status(self) -> dict[str, Any]:
        return {"has_client": self.has_client, "connected": self.connected}

    # ------------------------------------------------------ persistencia
    def _load_creds(self) -> None:
        self._creds = None
        if not self.credentials_path.exists():
            return
        try:
            data = json.loads(self.credentials_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and data.get("refresh_token"):
            self._creds = data

    def _save_creds(self, creds: dict[str, Any]) -> None:
        self.credentials_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.credentials_path.with_suffix(".json.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(creds, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.credentials_path)
        try:
            os.chmod(self.credentials_path, 0o600)
        except OSError:
            pass
        self._creds = creds

    def disconnect(self) -> None:
        self._creds = None
        try:
            self.credentials_path.unlink()
        except FileNotFoundError:
            pass

    # -------------------------------------------------------------- OAuth
    def build_auth_url(self, state: str) -> str:
        if not self.has_client:
            raise PickerAuthError(
                "Faltan el ID de cliente y el secreto de OAuth. Configúralos primero."
            )
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        return f"{AUTHORIZE_ENDPOINT}?{urlencode(params)}"

    def open_auth_page(self, state: str) -> str:
        url = self.build_auth_url(state)
        try:
            self._open(url)
        except Exception:
            pass
        return url

    def _token_request(self, data: dict[str, str]) -> dict[str, Any]:
        try:
            response = self._session.post(
                TOKEN_ENDPOINT,
                data=data,
                headers={"User-Agent": BROWSER_UA, "Accept": "application/json"},
                timeout=30,
            )
        except requests.RequestException as exc:
            raise PickerError(f"No se pudo contactar con Google: {exc}") from exc
        if response.status_code >= 400:
            message = ""
            try:
                body = response.json()
                message = body.get("error_description") or body.get("error") or ""
            except ValueError:
                message = response.text[:200]
            if data.get("grant_type") == "refresh_token" and response.status_code in (400, 401):
                raise PickerAuthError(
                    "La autorización de Google caducó o fue revocada. Vuelve a conectar."
                )
            raise PickerError(f"Google rechazó la solicitud de token: {message or response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise PickerError("Respuesta de token inválida de Google") from exc

    def exchange_code(self, code: str) -> dict[str, Any]:
        if not self.has_client:
            raise PickerAuthError("Faltan las credenciales de cliente OAuth")
        body = self._token_request(
            {
                "grant_type": "authorization_code",
                "code": code,
                "client_id": self.client_id,
                "client_secret": self.client_secret,
                "redirect_uri": self.redirect_uri,
            }
        )
        access = body.get("access_token")
        if not access:
            raise PickerError("Google no devolvió un token de acceso")
        previous_refresh = (self._creds or {}).get("refresh_token")
        refresh = body.get("refresh_token") or previous_refresh
        if not refresh:
            raise PickerError(
                "Google no devolvió un refresh token. Revoca el acceso de la app en tu "
                "cuenta de Google e inténtalo de nuevo."
            )
        creds = {
            "access_token": access,
            "refresh_token": refresh,
            "expiry": self._clock() + float(body.get("expires_in", 3600)) - 60.0,
            "token_type": body.get("token_type", "Bearer"),
            "scope": body.get("scope", SCOPE),
        }
        self._save_creds(creds)
        return creds

    def refresh_access_token(self) -> str:
        if not self.has_client:
            raise PickerAuthError("Faltan las credenciales de cliente OAuth")
        if not self.connected:
            raise PickerAuthError("No hay conexión con Google Fotos")
        body = self._token_request(
            {
                "grant_type": "refresh_token",
                "refresh_token": self._creds["refresh_token"],
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }
        )
        access = body.get("access_token")
        if not access:
            raise PickerAuthError("Google no renovó el acceso")
        creds = dict(self._creds)
        creds.update(
            {
                "access_token": access,
                "expiry": self._clock() + float(body.get("expires_in", 3600)) - 60.0,
                "refresh_token": body.get("refresh_token") or creds["refresh_token"],
            }
        )
        self._save_creds(creds)
        return access

    def access_token(self) -> str:
        if not self.connected:
            raise PickerAuthError("No hay conexión con Google Fotos")
        if self._creds.get("access_token") and self._clock() < float(self._creds.get("expiry") or 0):
            return self._creds["access_token"]
        return self.refresh_access_token()

    # --------------------------------------------------------------- API
    def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        expect_json: bool = True,
        timeout: float = 30,
    ) -> Any:
        if url.startswith("/"):
            url = PICKER_API + url
        for attempt in range(2):
            token = self.access_token()
            headers = {"Authorization": f"Bearer {token}", "User-Agent": BROWSER_UA}
            try:
                response = self._session.request(
                    method, url, params=params, json=json_body, headers=headers, timeout=timeout
                )
            except requests.RequestException as exc:
                raise PickerError(f"Error de red con Google Fotos: {exc}") from exc
            if response.status_code == 401 and attempt == 0:
                # Token caducado antes de lo previsto: forzamos renovación.
                self._creds["expiry"] = 0
                try:
                    self.refresh_access_token()
                except PickerAuthError:
                    raise
                continue
            if response.status_code >= 400:
                message = ""
                try:
                    payload = response.json()
                    message = (payload.get("error") or {}).get("message", "")
                except ValueError:
                    message = response.text[:200]
                if response.status_code in (401, 403) and "insufficient" in message.lower():
                    raise PickerAuthError("La autorización no tiene el permiso necesario.")
                raise PickerError(f"Google Fotos respondió {response.status_code}: {message or 'error'}")
            if not expect_json:
                return response.content
            try:
                return response.json()
            except ValueError as exc:
                raise PickerError("Respuesta JSON inválida de Google Fotos") from exc

    def create_session(self, max_items: int = MAX_PICK_ITEMS) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if max_items:
            payload["pickingConfig"] = {"maxItemCount": str(min(int(max_items), MAX_PICK_ITEMS))}
        session = self._request("POST", "/sessions", json_body=payload)
        if not isinstance(session, dict) or not session.get("id") or not session.get("pickerUri"):
            raise PickerError("Google Fotos no creó la sesión de selección")
        return session

    def get_session(self, session_id: str) -> dict[str, Any]:
        session = self._request("GET", f"/sessions/{quote(session_id, safe='')}")
        if not isinstance(session, dict):
            raise PickerError("Sesión de selección inválida")
        return session

    def delete_session(self, session_id: str) -> None:
        try:
            self._request(
                "DELETE",
                f"/sessions/{quote(session_id, safe='')}",
                expect_json=False,
                timeout=15,
            )
        except PickerError:
            pass

    def list_media_items(self, session_id: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        for _ in range(200):
            params: dict[str, Any] = {"sessionId": session_id, "pageSize": 100}
            if page_token:
                params["pageToken"] = page_token
            payload = self._request("GET", "/mediaItems", params=params)
            if not isinstance(payload, dict):
                raise PickerError("Lista de fotos inválida")
            page = payload.get("mediaItems") or []
            if isinstance(page, list):
                items.extend(i for i in page if isinstance(i, dict))
            page_token = payload.get("nextPageToken") or None
            if not page_token:
                break
        return items

    def download_media(self, base_url: str, max_edge: int = IMPORT_MAX_EDGE) -> tuple[bytes, str]:
        """Descarga una foto elegida con el sufijo de tamaño indicado."""
        if not isinstance(base_url, str) or not base_url.startswith("https://"):
            raise PickerError("URL de foto inválida")
        base = _SIZE_SUFFIX_RE.sub("", base_url)
        url = f"{base}=w{int(max_edge)}-h{int(max_edge)}"
        for attempt in range(2):
            token = self.access_token()
            try:
                response = self._session.get(
                    url,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "User-Agent": BROWSER_UA,
                        "Accept": "image/*,*/*;q=0.8",
                    },
                    timeout=60,
                )
            except requests.RequestException as exc:
                raise PickerError(f"No se pudo descargar una foto: {exc}") from exc
            if response.status_code == 401 and attempt == 0:
                self._creds["expiry"] = 0
                self.refresh_access_token()
                continue
            if response.status_code >= 400:
                raise PickerError(f"No se pudo descargar una foto (HTTP {response.status_code})")
            content_type = response.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
            data = response.content
            if not data:
                raise PickerError("Google devolvió una foto vacía")
            return data, content_type or "image/jpeg"
        raise PickerError("No se pudo descargar la foto tras renovar el acceso")
