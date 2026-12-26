"""Modo web: toda la biblioteca de Google Fotos usando la sesión del navegador.

Google no ofrece ninguna API oficial para leer automáticamente la biblioteca
privada completa (la Library API cerró sus permisos en marzo de 2025). Este
módulo usa la misma API web interna que ``photos.google.com`` utiliza en el
navegador (RPC ``lcxiM`` sobre ``batchexecute``) con las cookies de una sesión
iniciada en la ventana QWebEngine del marco.

Características:
  * Solo se guarda la lista de fotos (URL base, fecha y tamaño). Las imágenes
    se piden una a una, redimensionadas y en caché temporal (como los álbumes
    compartidos); nunca se descarga la biblioteca completa.
  * La sesión (cookies) se guarda en un archivo privado (0600) del directorio
    de datos local. No se envía a ningún servidor que no sea Google.
  * Es una API no documentada: puede cambiar sin aviso y su uso automatizado
    puede chocar con los términos de servicio de Google. Úsalo solo con tu
    propia cuenta y bajo tu responsabilidad.
"""

from __future__ import annotations

import json
import os
import random
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

import requests

from .. import BROWSER_UA

PHOTOS_URL = "https://photos.google.com/"
RPC_LIBRARY = "lcxiM"
PAGE_SIZE = 500
MAX_PHOTOS = 50_000
MAX_PAGES = 400
MIN_INTERVAL = 0.35
JITTER = 0.15

_VIDEO_DURATION_KEY = "76647426"
_SIZE_SUFFIX_RE = re.compile(r"=[wh]\d+(?:-[a-z0-9]+)*$", re.IGNORECASE)
_COOKIE_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_MIN_TS_MS = -5_364_662_400_000
_MAX_TS_MS = 4_102_444_800_000

# Nombres de cookies que delatan una sesión de Google iniciada.
_AUTH_COOKIE_MARKERS = ("SID", "SAPISID", "APISID", "HSID", "SSID")


class GoogleWebError(Exception):
    """No se pudo leer la biblioteca web de Google Fotos."""


class GoogleWebAuthError(GoogleWebError):
    """No hay sesión o Google la ha rechazado (hay que iniciar sesión otra vez)."""


class GoogleWebCancelled(GoogleWebError):
    """La sincronización se canceló."""


@dataclass
class WebPhoto:
    media_key: str
    base_url: str
    width: int | None = None
    height: int | None = None
    captured_ms: int | None = None


@dataclass
class WebLibraryScan:
    photos: list[WebPhoto] = field(default_factory=list)
    complete: bool = True
    pages: int = 0
    skipped: int = 0
    warning: str | None = None
    email: str | None = None


# --------------------------------------------------------------------------
# Cookies / sesión
# --------------------------------------------------------------------------

def _clean_cookie_value(value: Any) -> str:
    if isinstance(value, (bytes, bytearray)):
        value = bytes(value).decode("utf-8", "replace")
    if not isinstance(value, str):
        raise GoogleWebError("El valor de una cookie no es válido")
    if len(value) > 16384 or "\n" in value or "\r" in value:
        raise GoogleWebError("El valor de una cookie no es válido")
    return value


def sanitize_cookies(cookies: Any) -> list[dict[str, Any]]:
    """Valida y normaliza la lista de cookies de la sesión web."""
    if not isinstance(cookies, list) or not cookies:
        raise GoogleWebError("No se recibieron cookies de la sesión de Google.")
    if len(cookies) > 400:
        raise GoogleWebError("Demasiadas cookies en la sesión.")
    result: list[dict[str, Any]] = []
    names: set[str] = set()
    for raw in cookies:
        if not isinstance(raw, dict):
            raise GoogleWebError("Cookie inválida")
        name = raw.get("name")
        if not isinstance(name, str) or not _COOKIE_NAME_RE.fullmatch(name) or len(name) > 128:
            raise GoogleWebError("El nombre de una cookie no es válido")
        value = _clean_cookie_value(raw.get("value", ""))
        domain = raw.get("domain")
        if not isinstance(domain, str) or not domain.strip():
            domain = ".google.com"
        domain = domain.strip().lower()[:253]
        if "://" in domain or "/" in domain or " " in domain:
            raise GoogleWebError("El dominio de una cookie no es válido")
        path = raw.get("path")
        if not isinstance(path, str) or not path.startswith("/"):
            path = "/"
        path = path[:512]
        cookie: dict[str, Any] = {"name": name, "value": value, "domain": domain, "path": path}
        if raw.get("secure") is True:
            cookie["secure"] = True
        if raw.get("http_only") is True:
            cookie["http_only"] = True
        expiration = raw.get("expiration")
        if isinstance(expiration, (int, float)) and not isinstance(expiration, bool) and expiration > 0:
            cookie["expiration"] = float(expiration)
        # Si el mismo nombre aparece repetido, nos quedamos con la última
        # versión (QWebEngine puede emitir actualizaciones de la misma cookie).
        key = (name, domain, path)
        if key in names:
            for index, existing in enumerate(result):
                if (existing["name"], existing["domain"], existing["path"]) == key:
                    result[index] = cookie
                    break
            names.add(key)
            continue
        names.add(key)
        result.append(cookie)
    if not any(
        any(marker in c["name"].upper() for marker in _AUTH_COOKIE_MARKERS) and c["value"]
        for c in result
    ):
        raise GoogleWebError(
            "No se encontraron cookies de una sesión iniciada de Google. "
            "Inicia sesión en Google Fotos en la ventana antes de guardar."
        )
    return result


def cookie_header(cookies: list[dict[str, Any]]) -> str:
    """Cabecera ``Cookie`` con las cookies de Google (para photos.google.com)."""
    by_name: dict[str, str] = {}
    for cookie in cookies:
        domain = str(cookie.get("domain") or "").lower()
        if domain and domain not in ("google.com", ".google.com", "photos.google.com", ".photos.google.com"):
            continue
        by_name[str(cookie["name"])] = str(cookie.get("value") or "")
    return "; ".join(f"{name}={value}" for name, value in by_name.items())


def image_cookie_header(cookies: list[dict[str, Any]], host: str | None = None) -> str:
    """Cabecera ``Cookie`` para descargar imágenes desde hosts de Google Fotos.

    Incluye las cookies de dominio padre (``.google.com`` / ``.googleusercontent.com``)
    y las específicas del host de imagen (p. ej. ``OSID`` de
    ``photos.fife.usercontent.google.com``), dando prioridad a las más específicas.
    """
    target = (host or "").strip().lower()
    general: dict[str, str] = {}
    specific: dict[str, str] = {}
    for cookie in cookies:
        domain = str(cookie.get("domain") or "").strip().lower()
        name = str(cookie["name"])
        value = str(cookie.get("value") or "")
        if not domain or domain in ("google.com", ".google.com"):
            general[name] = value
        elif target and (target == domain or target == domain.lstrip(".") or target.endswith("." + domain.lstrip("."))):
            specific[name] = value
        elif domain in ("googleusercontent.com", ".googleusercontent.com", "photos.fife.usercontent.google.com"):
            general.setdefault(name, value)
    merged = {**general, **specific}
    return "; ".join(f"{name}={value}" for name, value in merged.items())


def merge_response_cookies(
    existing: list[dict[str, Any]],
    response: Any,
) -> tuple[list[dict[str, Any]], bool]:
    """Incorpora cookies nuevas/renovadas (Set-Cookie) devueltas por Google."""
    jar = getattr(response, "cookies", None)
    if jar is None:
        return existing, False
    try:
        items = list(jar)
    except TypeError:
        return existing, False
    if not items:
        return existing, False

    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for c in existing:
        by_key[(str(c["name"]), str(c.get("domain") or ".google.com").lower(), str(c.get("path") or "/"))] = dict(c)

    changed = False
    for cookie in items:
        name = getattr(cookie, "name", None)
        value = getattr(cookie, "value", None)
        if not name or value is None or not _COOKIE_NAME_RE.match(str(name)):
            continue
        domain = str(getattr(cookie, "domain", "") or ".google.com").lower()
        if "google.com" not in domain:
            continue
        path = str(getattr(cookie, "path", "") or "/")
        key = (str(name), domain, path)
        rec: dict[str, Any] = {
            "name": str(name),
            "value": str(value),
            "domain": domain,
            "path": path,
            "secure": bool(getattr(cookie, "secure", True)),
            "http_only": False,
        }
        exp = getattr(cookie, "expires", None)
        if isinstance(exp, (int, float)) and exp > 0:
            rec["expiration"] = float(exp)
        prev = by_key.get(key)
        if prev is None or prev.get("value") != rec["value"]:
            by_key[key] = rec
            changed = True
    if not changed:
        return existing, False
    return list(by_key.values()), True


def save_session_file(
    path: Path,
    cookies: Any,
    user_agent: str | None = None,
    *,
    email: str | None = None,
) -> dict[str, Any]:
    """Guarda la sesión web (cookies + user-agent) con permisos 0600."""
    clean = sanitize_cookies(cookies)
    agent = user_agent.strip()[:400] if isinstance(user_agent, str) and user_agent.strip() else BROWSER_UA
    data: dict[str, Any] = {
        "version": 1,
        "saved_at": time.time(),
        "user_agent": agent,
        "cookies": clean,
    }
    if email:
        data["email"] = email
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    return data


def load_session_file(path: Path) -> dict[str, Any] | None:
    """Lee la sesión web guardada; devuelve None si no existe o no es válida."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    try:
        cookies = sanitize_cookies(raw.get("cookies"))
    except GoogleWebError:
        return None
    user_agent = raw.get("user_agent")
    saved_at = raw.get("saved_at")
    return {
        "version": 1,
        "cookies": cookies,
        "user_agent": user_agent if isinstance(user_agent, str) and user_agent.strip() else BROWSER_UA,
        "saved_at": float(saved_at) if isinstance(saved_at, (int, float)) else 0.0,
        "email": raw.get("email") if isinstance(raw.get("email"), str) else None,
    }


def remove_session_file(path: Path) -> None:
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


# --------------------------------------------------------------------------
# Parseo del HTML y de las respuestas RPC
# --------------------------------------------------------------------------

class _GdScript(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._inside = False
        self.text: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script" and ("data-id", "_gd") in attrs and self.text is None:
            self._inside = True
            self.text = ""

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._inside = False

    def handle_data(self, data: str) -> None:
        if self._inside and self.text is not None:
            self.text += data


def _first_object(text: str, start: int) -> dict[str, Any] | None:
    brace = text.find("{", start)
    if brace < 0:
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(text, brace)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def parse_main_page(page_body: str) -> dict[str, Any] | None:
    """Extrae ``window.WIZ_global_data`` de la página de photos.google.com."""
    finder = _GdScript()
    try:
        finder.feed(page_body)
        finder.close()
    except Exception:  # noqa: BLE001 - HTML mal formado: probamos el respaldo
        finder.text = None
    if finder.text:
        found = _first_object(finder.text, max(0, finder.text.find("WIZ_global_data")))
        if found is not None:
            return found
    marker = page_body.find("WIZ_global_data")
    while marker >= 0:
        equals = page_body.find("=", marker)
        if equals >= 0 and page_body[marker + len("WIZ_global_data") : equals].strip() == "":
            found = _first_object(page_body, equals)
            if found is not None:
                return found
        marker = page_body.find("WIZ_global_data", marker + 1)
    return None


def parse_envelopes(response_body: str) -> list[list[Any]]:
    """Devuelve las entradas ``wrb.fr``/``er`` de todas las líneas de batchexecute."""
    entries: list[list[Any]] = []
    for line in response_body.split("\n"):
        line = line.strip()
        if not line.startswith("[") or ('"wrb.fr"' not in line and '"er"' not in line):
            continue
        try:
            chunk = json.loads(line)
        except ValueError:
            continue
        if not isinstance(chunk, list):
            continue
        for entry in chunk:
            if isinstance(entry, list) and entry and entry[0] in ("wrb.fr", "er"):
                entries.append(entry)
    return entries


def _strip_size_suffix(url: str) -> str:
    return _SIZE_SUFFIX_RE.sub("", url.strip())


def _is_video_item(item: list[Any]) -> bool:
    for value in item[8:]:
        if isinstance(value, dict) and value.get(_VIDEO_DURATION_KEY):
            return True
    return False


def parse_library_item(raw: Any) -> WebPhoto | None:
    """Convierte un elemento de ``lcxiM`` en WebPhoto, o None si no es una foto."""
    if not isinstance(raw, list) or len(raw) < 3:
        return None
    media_key = raw[0]
    if not isinstance(media_key, str) or not media_key:
        return None
    thumb = raw[1]
    if not isinstance(thumb, list) or not thumb:
        return None
    base_url = thumb[0]
    if not isinstance(base_url, str):
        return None
    base_url = _strip_size_suffix(base_url)
    if not base_url.startswith("https://"):
        return None
    host = (urlsplit(base_url).hostname or "").lower()
    if host not in ("photos.fife.usercontent.google.com", "photos.googleusercontent.com") and not re.fullmatch(
        r"lh[0-9]\.googleusercontent\.com", host
    ):
        return None
    if _is_video_item(raw):
        return None
    width = thumb[1] if len(thumb) > 1 and isinstance(thumb[1], int) and not isinstance(thumb[1], bool) else None
    height = thumb[2] if len(thumb) > 2 and isinstance(thumb[2], int) and not isinstance(thumb[2], bool) else None
    if width is not None and width <= 0:
        width = None
    if height is not None and height <= 0:
        height = None
    captured = raw[2]
    captured_ms: int | None = None
    if isinstance(captured, (int, float)) and not isinstance(captured, bool):
        candidate = int(captured)
        if _MIN_TS_MS <= candidate <= _MAX_TS_MS:
            captured_ms = candidate
    return WebPhoto(
        media_key=media_key,
        base_url=base_url,
        width=width,
        height=height,
        captured_ms=captured_ms,
    )


def parse_library_page(data: Any) -> tuple[list[WebPhoto], str | None, int]:
    """Parsea el resultado de ``lcxiM`` → (fotos, token siguiente, omitidos)."""
    if not isinstance(data, list):
        raise GoogleWebError("Google Fotos devolvió una página con formato inesperado.")
    raw_items = data[0] if data and isinstance(data[0], list) else []
    next_token = data[1] if len(data) > 1 and isinstance(data[1], str) and data[1] else None
    photos: list[WebPhoto] = []
    skipped = 0
    for raw in raw_items:
        photo = parse_library_item(raw)
        if photo is None:
            skipped += 1
        else:
            photos.append(photo)
    return photos, next_token, skipped


# --------------------------------------------------------------------------
# Cliente
# --------------------------------------------------------------------------

class GoogleWebClient:
    """Cliente mínimo de la API web de Google Fotos (solo lectura)."""

    def __init__(
        self,
        cookies: list[dict[str, Any]],
        *,
        user_agent: str | None = None,
        session: requests.Session | None = None,
        timeout: tuple[float, float] = (10.0, 30.0),
        min_interval: float = MIN_INTERVAL,
        jitter: float = JITTER,
        sleep: Callable[[float], Any] = time.sleep,
        on_cookies_updated: Callable[[list[dict[str, Any]]], Any] | None = None,
    ):
        self.cookies = sanitize_cookies(cookies)
        self._cookie_header = cookie_header(self.cookies)
        self._on_cookies_updated = on_cookies_updated
        self._user_agent = (user_agent or BROWSER_UA).strip()
        self._session = session or requests.Session()
        self._timeout = timeout
        self._min_interval = max(0.0, float(min_interval))
        self._jitter = max(0.0, float(jitter))
        self._sleep = sleep
        self._global: dict[str, Any] | None = None
        self.email: str | None = None
        self._rpc_url: str | None = None

    # ------------------------------------------------------------- cabeceras
    def _base_headers(self) -> dict[str, str]:
        headers = {
            "User-Agent": self._user_agent,
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            "Cookie": self._cookie_header,
        }
        return headers

    def _page_headers(self) -> dict[str, str]:
        headers = self._base_headers()
        headers.update(
            {
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            }
        )
        return headers

    def _rpc_headers(self) -> dict[str, str]:
        headers = self._base_headers()
        headers.update(
            {
                "Accept": "*/*",
                "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
                "Origin": "https://photos.google.com",
                "Referer": "https://photos.google.com/",
                "X-Same-Domain": "1",
            }
        )
        return headers

    def _capture_cookies(self, response: Any) -> None:
        updated, changed = merge_response_cookies(self.cookies, response)
        if changed:
            self.cookies = updated
            self._cookie_header = cookie_header(self.cookies)
            if self._on_cookies_updated is not None:
                try:
                    self._on_cookies_updated(self.cookies)
                except Exception:  # noqa: BLE001
                    pass

    # ---------------------------------------------------------------- sesión
    def bootstrap(self) -> dict[str, Any]:
        """Carga la página principal y obtiene el token necesario para los RPC."""
        try:
            response = self._session.get(PHOTOS_URL, headers=self._page_headers(), timeout=self._timeout)
        except requests.RequestException as exc:
            raise GoogleWebError(f"No se pudo conectar con Google Fotos: {exc}") from exc
        self._capture_cookies(response)
        final_url = str(getattr(response, "url", "") or PHOTOS_URL)
        host = (urlsplit(final_url).hostname or "").lower()
        if host != "photos.google.com" or "/photos/about" in final_url:
            raise GoogleWebAuthError(
                "La sesión de Google Fotos ha caducado o no es válida. Vuelve a iniciar sesión."
            )
        if getattr(response, "status_code", 0) != 200:
            raise GoogleWebError(f"Google Fotos respondió HTTP {getattr(response, 'status_code', '?')}.")
        global_data = parse_main_page(getattr(response, "text", "") or "")
        if not isinstance(global_data, dict):
            raise GoogleWebAuthError(
                "Google no reconoció la sesión (puede haber caducado). Vuelve a iniciar sesión."
            )
        required = ("FdrFJe", "cfb2h", "SNlM0e")
        if any(not global_data.get(key) for key in required):
            raise GoogleWebAuthError(
                "La sesión de Google Fotos está incompleta. Vuelve a iniciar sesión."
            )
        rpc_prefix = global_data.get("Im6cmf") or "/_/PhotosUi"
        if not isinstance(rpc_prefix, str) or not rpc_prefix.startswith("/") or "://" in rpc_prefix:
            raise GoogleWebError("Google Fotos devolvió una ruta de API no válida.")
        self._global = global_data
        self._rpc_url = f"https://photos.google.com{rpc_prefix}/data/batchexecute"
        email = global_data.get("oPEP7c")
        self.email = email if isinstance(email, str) and "@" in email else None
        return global_data

    # ------------------------------------------------------------------ RPC
    def _library_rpc(self, page_id: str | None) -> list[Any]:
        if self._global is None or self._rpc_url is None:
            self.bootstrap()
        assert self._global is not None and self._rpc_url is not None
        payload = [page_id, None, PAGE_SIZE, None, 1, 1]
        f_req = json.dumps(
            [[[RPC_LIBRARY, json.dumps(payload, separators=(",", ":")), None, "generic"]]],
            separators=(",", ":"),
        )
        body = f"f.req={quote(f_req, safe='')}&at={quote(str(self._global['SNlM0e']), safe='')}"
        params = {
            "rpcids": RPC_LIBRARY,
            "source-path": "/",
            "f.sid": str(self._global["FdrFJe"]),
            "bl": str(self._global["cfb2h"]),
            "rt": "c",
        }
        response = None
        for attempt in range(3):
            try:
                response = self._session.post(
                    self._rpc_url,
                    params=params,
                    data=body,
                    headers=self._rpc_headers(),
                    timeout=self._timeout,
                )
            except requests.RequestException as exc:
                if attempt < 2:
                    self._sleep(1.0 + attempt)
                    continue
                raise GoogleWebError(f"No se pudo conectar con Google Fotos: {exc}") from exc
            status = int(getattr(response, "status_code", 0) or 0)
            if status >= 500 and attempt < 2:
                self._sleep(1.0 + attempt)
                continue
            break
        if response is None:
            raise GoogleWebError("No se pudo conectar con Google Fotos.")
        status = int(getattr(response, "status_code", 0) or 0)
        text = getattr(response, "text", "") or ""
        if status in (401, 403):
            raise GoogleWebAuthError(
                "Google rechazó la sesión de Google Fotos. Vuelve a iniciar sesión."
            )
        if status == 429:
            raise GoogleWebError("Google ha limitado temporalmente las peticiones. Prueba más tarde.")
        if status != 200:
            raise GoogleWebError(f"Google Fotos respondió HTTP {status}.")

        entries = parse_envelopes(text)
        data: Any = None
        found = False
        for entry in entries:
            if entry[0] == "er":
                code = entry[1] if len(entry) > 1 else ""
                if code in (401, 403):
                    raise GoogleWebAuthError(
                        "Google rechazó la sesión de Google Fotos. Vuelve a iniciar sesión."
                    )
                raise GoogleWebError(f"Google Fotos devolvió un error ({code}).")
            if entry[0] != "wrb.fr":
                continue
            rpcid = entry[1] if len(entry) > 1 else ""
            if rpcid != RPC_LIBRARY:
                continue
            raw = entry[2] if len(entry) > 2 else None
            if isinstance(raw, str) and raw:
                try:
                    data = json.loads(raw)
                except ValueError as exc:
                    raise GoogleWebError("Google Fotos devolvió una respuesta ilegible.") from exc
            found = True
            break
        if not found:
            lowered = text.lower()
            if "accounts.google.com" in lowered or "<html" in lowered or "sign in" in lowered:
                raise GoogleWebAuthError(
                    "La sesión de Google Fotos ha caducado. Vuelve a iniciar sesión."
                )
            raise GoogleWebError("Google Fotos devolvió una respuesta inesperada. Inténtalo de nuevo.")
        if data is None:
            raise GoogleWebAuthError(
                "La sesión de Google Fotos ha caducado o no es válida. Vuelve a iniciar sesión."
            )
        if not isinstance(data, list):
            raise GoogleWebError("Google Fotos devolvió una página con formato inesperado.")
        return data

    # -------------------------------------------------------------- listado
    def _pace(self, cancel: threading.Event | None) -> None:
        if cancel is not None and cancel.is_set():
            raise GoogleWebCancelled("Sincronización cancelada.")
        if self._min_interval <= 0 and self._jitter <= 0:
            return
        total = self._min_interval + (random.uniform(0, self._jitter) if self._jitter > 0 else 0.0)
        deadline = time.monotonic() + total
        while True:
            if cancel is not None and cancel.is_set():
                raise GoogleWebCancelled("Sincronización cancelada.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if cancel is not None:
                if cancel.wait(min(remaining, 0.1)):
                    raise GoogleWebCancelled("Sincronización cancelada.")
            else:
                self._sleep(min(remaining, 0.1))

    def list_photos(
        self,
        *,
        progress: Callable[[int, int], Any] | None = None,
        cancel: threading.Event | None = None,
        max_photos: int = MAX_PHOTOS,
        max_pages: int = MAX_PAGES,
    ) -> WebLibraryScan:
        """Recorre toda la biblioteca (solo fotos) página a página."""
        self.bootstrap()
        photos: list[WebPhoto] = []
        seen_keys: set[str] = set()
        seen_tokens: set[str] = set()
        page_id: str | None = None
        pages = 0
        skipped = 0
        complete = True
        warning: str | None = None

        while True:
            if cancel is not None and cancel.is_set():
                raise GoogleWebCancelled("Sincronización cancelada.")
            data = self._library_rpc(page_id)
            pages += 1
            page_photos, next_token, page_skipped = parse_library_page(data)
            skipped += page_skipped
            for photo in page_photos:
                if photo.media_key in seen_keys:
                    continue
                seen_keys.add(photo.media_key)
                photos.append(photo)
                if len(photos) >= max_photos:
                    complete = False
                    warning = f"Se alcanzó el límite de {max_photos} fotos."
                    break
            if progress is not None:
                try:
                    progress(len(photos), pages)
                except Exception:  # noqa: BLE001 - el progreso nunca debe romper la lectura
                    pass
            if not complete:
                break
            if not next_token:
                break
            if next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            page_id = next_token
            if pages >= max_pages:
                complete = False
                warning = f"Se alcanzó el límite de {max_pages} páginas; la biblioteca puede estar incompleta."
                break
            self._pace(cancel)

        if complete and skipped:
            extra = f"Se omitieron {skipped} vídeo(s) o elemento(s) no compatibles."
            warning = f"{warning} {extra}".strip() if warning else extra
        return WebLibraryScan(
            photos=photos,
            complete=complete,
            pages=pages,
            skipped=skipped,
            warning=warning,
            email=self.email,
        )

    def get_public_session(self) -> dict[str, Any]:
        """Copia de la sesión sin cookies (para diagnósticos)."""
        return {"saved": True, "email": self.email, "cookie_count": len(self.cookies)}
