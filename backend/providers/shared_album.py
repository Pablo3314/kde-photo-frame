"""Lector de álbumes públicos (compartidos por enlace) de Google Fotos.

Google retiró el 31 de marzo de 2025 los scopes de la Library API que permitían
leer toda la biblioteca. Lo que sigue funcionando para un álbum compartido por
enlace es su página pública: el HTML incrusta los primeros elementos y la
misma página pide las siguientes páginas a ``batchexecute`` (RPC ``snAcKc``).
Todo son endpoints públicos sin autenticación, pero NO forman parte de la API
oficial y Google puede cambiarlos sin aviso.

Este módulo está aislado a propósito para que, si cambia el formato, sólo haya
que tocar aquí. El parser es tolerante: si una página falla se devuelve lo
obtenido marcando ``complete=False`` para que el servicio no borre fotos.
"""

from __future__ import annotations

import html as html_lib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlencode, urlsplit, urlunsplit

import requests

from .. import BROWSER_UA

DEFAULT_TIMEOUT = 30.0
PAGE_SIZE = 300
MAX_ITEMS = 20_000
MAX_PAGES = 100

_BATCH_URL = "https://photos.google.com/u/0/_/PhotosUi/data/batchexecute"
_AF_BLOCK_RE = re.compile(r"AF_initDataCallback\s*\(\s*\{", re.DOTALL)
_DATA_KEY_RE = re.compile(r"[\s,{]data\s*:\s*\[", re.DOTALL)
_SNACKC_REQUEST_RE = re.compile(
    r"snAcKc[^}]*?request:\s*\[\s*\"([A-Za-z0-9_-]+)\"\s*,\s*null\s*,\s*null\s*,\s*\"([A-Za-z0-9_-]+)\"",
    re.DOTALL,
)
_SIZE_SUFFIX_RE = re.compile(r"=[wh]\d+(?:-[a-z0-9]+)*$", re.IGNORECASE)
_TITLE_HTML_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_OG_TITLE_RE = re.compile(
    r"<meta[^>]+(?:property|name)=[\"']og:title[\"'][^>]+content=[\"']([^\"']*)[\"']",
    re.IGNORECASE,
)
_VIDEO_DURATION_KEY = "76647426"

# Rango plausible de epoch en milisegundos (1800 .. 2100).
_MIN_TS_MS = -5_364_662_400_000
_MAX_TS_MS = 4_102_444_800_000


class SharedAlbumError(Exception):
    """No se pudo leer el álbum compartido."""


@dataclass
class AlbumPhoto:
    raw_id: str
    base_url: str
    width: int | None = None
    height: int | None = None
    captured_ms: int | None = None


@dataclass
class AlbumScrape:
    title: str
    album_key: str
    items: list[AlbumPhoto] = field(default_factory=list)
    complete: bool = True
    start_ms: int | None = None
    end_ms: int | None = None
    cover_url: str | None = None
    pages: int = 0
    warning: str | None = None


@dataclass
class _AlbumKeys:
    album_key: str
    auth_key: str


# --------------------------------------------------------------------------
# Utilidades de URL / título
# --------------------------------------------------------------------------

def normalize_album_url(url: str) -> str:
    """Valida un enlace de álbum compartido y lo devuelve normalizado.

    Acepta enlaces cortos ``https://photos.app.goo.gl/<id>`` y enlaces largos
    ``https://photos.google.com/share/<album>?key=<key>``.
    """
    if not isinstance(url, str):
        raise SharedAlbumError("El enlace del álbum no es válido")
    candidate = url.strip()
    if not candidate:
        raise SharedAlbumError("Introduce un enlace de álbum compartido")
    if "://" not in candidate:
        candidate = "https://" + candidate
    try:
        parts = urlsplit(candidate)
    except ValueError as exc:
        raise SharedAlbumError("El enlace del álbum no es válido") from exc
    if parts.scheme != "https":
        raise SharedAlbumError("El enlace debe empezar por https://")
    host = (parts.hostname or "").lower()
    if host == "photos.app.goo.gl":
        code = parts.path.strip("/").split("/")[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,}", code):
            raise SharedAlbumError("El enlace corto de Google Fotos no es válido")
        return f"https://photos.app.goo.gl/{code}"
    if host in ("photos.google.com", "www.photos.google.com"):
        if not parts.path.startswith("/share/"):
            raise SharedAlbumError("El enlace debe ser un álbum compartido de Google Fotos")
        album_key = parts.path[len("/share/"):].strip("/").split("/")[0]
        query = parse_qs(parts.query)
        key = (query.get("key") or [""])[0]
        if not album_key or not key:
            raise SharedAlbumError(
                "Al enlace largo le falta la clave. Copia el enlace completo desde Google Fotos."
            )
        return f"https://photos.google.com/share/{album_key}?{urlencode({'key': key})}"
    raise SharedAlbumError(
        "Solo se admiten enlaces de photos.app.goo.gl o photos.google.com/share/…"
    )


def _clean_title(text: str | None) -> str:
    if not text:
        return ""
    value = html_lib.unescape(text).strip()
    value = re.sub(r"\s*-\s*Google Photos\s*$", "", value, flags=re.IGNORECASE).strip()
    # og:title suele ser "Título · 1 ene 2020 – 2 feb 2023 📸"
    value = re.sub(r"\s*·\s*[^·]*(?:\d{4}|📸).*$", "", value).strip()
    if "📸" in value:
        value = value.split("📸", 1)[0].strip()
    return value.strip(" ·–-")


def _extract_titles(html: str) -> tuple[str, str]:
    """Devuelve (título de <title>, título de og:title) ya limpios."""
    title = ""
    m = _TITLE_HTML_RE.search(html)
    if m:
        title = _clean_title(m.group(1))
    og = ""
    m = _OG_TITLE_RE.search(html)
    if m:
        og = _clean_title(m.group(1))
        if og.lower() in ("shared album", "álbum compartido", "new photo"):
            # "New photo" no es un título útil; preferimos <title>.
            og = ""
    return title, og


def _extract_keys_from_html(html: str) -> _AlbumKeys | None:
    m = _SNACKC_REQUEST_RE.search(html)
    if not m:
        return None
    return _AlbumKeys(album_key=m.group(1), auth_key=m.group(2))


def _keys_from_url(final_url: str) -> _AlbumKeys | None:
    parts = urlsplit(final_url)
    m = re.search(r"/share/([^/?#]+)", parts.path)
    if not m:
        return None
    key = (parse_qs(parts.query).get("key") or [""])[0]
    if not key:
        return None
    return _AlbumKeys(album_key=m.group(1), auth_key=key)


# --------------------------------------------------------------------------
# Parser de elementos
# --------------------------------------------------------------------------

def _looks_like_ts_ms(value: Any) -> bool:
    return type(value) is int and _MIN_TS_MS <= value <= _MAX_TS_MS


def _strip_size_suffix(url: str) -> str:
    return _SIZE_SUFFIX_RE.sub("", url)


def _contains_key(node: Any, key: str, depth: int = 0) -> bool:
    if depth > 6:
        return False
    if isinstance(node, dict):
        if key in node:
            return True
        return any(_contains_key(v, key, depth + 1) for v in node.values())
    if isinstance(node, list):
        return any(_contains_key(v, key, depth + 1) for v in node)
    return False


def _parse_album_item(raw: Any) -> AlbumPhoto | None:
    """Convierte un elemento crudo de Google en AlbumPhoto (o None si se ignora).

    Los vídeos (clave ``76647426`` = duración) se descartan. Las fotos Live /
    Motion Photos sí se conservan como imagen fija: su URL apunta a la foto.
    """
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    raw_id = raw[0] if isinstance(raw[0], str) and raw[0] else None
    visual = raw[1]
    if not raw_id or not isinstance(visual, list) or len(visual) < 3:
        return None
    url = visual[0]
    if not isinstance(url, str) or not url.startswith("http"):
        return None
    width = visual[1] if isinstance(visual[1], int) and visual[1] > 0 else None
    height = visual[2] if isinstance(visual[2], int) and visual[2] > 0 else None
    if _contains_key(raw, _VIDEO_DURATION_KEY):
        return None  # vídeo
    captured = raw[2] if len(raw) > 2 and _looks_like_ts_ms(raw[2]) else None
    return AlbumPhoto(
        raw_id=raw_id,
        base_url=_strip_size_suffix(url),
        width=width,
        height=height,
        captured_ms=captured,
    )


# --------------------------------------------------------------------------
# batchexecute (paginación)
# --------------------------------------------------------------------------

def _parse_batch_response(body: str) -> tuple[list[Any], str | None, list[Any] | None]:
    """Extrae (elementos crudos, token siguiente, metadatos del álbum)."""
    for line in body.splitlines():
        line = line.strip()
        if not line.startswith("["):
            continue
        try:
            outer = json.loads(line)
        except ValueError:
            continue
        if not isinstance(outer, list):
            continue
        for entry in outer:
            if (
                isinstance(entry, list)
                and len(entry) >= 3
                and entry[0] == "wrb.fr"
                and entry[1] == "snAcKc"
                and isinstance(entry[2], str)
            ):
                try:
                    inner = json.loads(entry[2])
                except ValueError:
                    continue
                if not isinstance(inner, list):
                    continue
                raw_items = inner[1] if len(inner) > 1 and isinstance(inner[1], list) else []
                token = inner[2] if len(inner) > 2 and isinstance(inner[2], str) and inner[2] else None
                meta = inner[3] if len(inner) > 3 and isinstance(inner[3], list) else None
                return raw_items, token, meta
    raise SharedAlbumError("Google Fotos devolvió una respuesta inesperada")


def _fetch_album_page(
    session: requests.Session,
    keys: _AlbumKeys,
    referer: str,
    token: str | None,
    timeout: float,
) -> tuple[list[Any], str | None, list[Any] | None]:
    inner = json.dumps([keys.album_key, token or None, None, keys.auth_key])
    envelope = json.dumps([[["snAcKc", inner, None, "generic"]]])
    url = (
        f"{_BATCH_URL}?rpcids=snAcKc&source-path=/share/{quote(keys.album_key)}"
    )
    headers = {
        "User-Agent": BROWSER_UA,
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "Accept": "*/*",
        "Origin": "https://photos.google.com",
        "Referer": referer,
    }
    try:
        response = session.post(url, data=f"f.req={quote(envelope)}", headers=headers, timeout=timeout)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise SharedAlbumError(f"Error de red al paginar el álbum: {exc}") from exc
    return _parse_batch_response(response.text)


def _album_meta_from_batch(meta: list[Any] | None) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if not isinstance(meta, list):
        return result
    if len(meta) > 1 and isinstance(meta[1], str) and meta[1].strip():
        result["title"] = meta[1].strip()
    if len(meta) > 2 and isinstance(meta[2], list):
        dates = meta[2]
        if len(dates) > 0 and _looks_like_ts_ms(dates[0]):
            result["start_ms"] = dates[0]
        if len(dates) > 1 and _looks_like_ts_ms(dates[1]):
            result["end_ms"] = dates[1]
    if (
        len(meta) > 4
        and isinstance(meta[4], list)
        and meta[4]
        and isinstance(meta[4][0], str)
        and meta[4][0].startswith("http")
    ):
        result["cover_url"] = _strip_size_suffix(meta[4][0])
    return result


# --------------------------------------------------------------------------
# Fallback: primeros elementos incrustados en el HTML
# --------------------------------------------------------------------------

def _balanced_close(text: str, open_idx: int, open_char: str, close_char: str) -> int | None:
    if open_idx >= len(text) or text[open_idx] != open_char:
        return None
    depth = 0
    in_string: str | None = None
    i = open_idx
    n = len(text)
    while i < n:
        c = text[i]
        if in_string is not None:
            if c == "\\":
                i += 2
                continue
            if c == in_string:
                in_string = None
            i += 1
            continue
        if c in ("'", '"'):
            in_string = c
            i += 1
            continue
        if c == open_char:
            depth += 1
        elif c == close_char:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _iter_af_data_blobs(html: str):
    for match in _AF_BLOCK_RE.finditer(html):
        block_end = _balanced_close(html, match.end() - 1, "{", "}")
        if block_end is None:
            continue
        block = html[match.end() - 1: block_end + 1]
        data_match = _DATA_KEY_RE.search(block)
        if data_match is None:
            continue
        open_pos = data_match.end() - 1
        close_pos = _balanced_close(block, open_pos, "[", "]")
        if close_pos is None:
            continue
        yield block[open_pos: close_pos + 1]


def _looks_like_album_item_shape(raw: Any) -> bool:
    """Forma de un elemento de álbum, sin filtrar todavía vídeos."""
    return (
        isinstance(raw, list)
        and len(raw) >= 2
        and isinstance(raw[0], str)
        and bool(raw[0])
        and isinstance(raw[1], list)
        and len(raw[1]) >= 3
        and isinstance(raw[1][0], str)
        and raw[1][0].startswith("http")
    )


def _collect_album_item_lists(node: Any, out: list[list[Any]] | None = None) -> list[list[Any]]:
    out = out if out is not None else []
    if isinstance(node, list):
        if node and all(_looks_like_album_item_shape(item) for item in node[:20]):
            out.append(node)
        for child in node:
            _collect_album_item_lists(child, out)
    elif isinstance(node, dict):
        for child in node.values():
            _collect_album_item_lists(child, out)
    return out


def parse_album_html(html: str) -> list[AlbumPhoto]:
    """Extrae las fotos incrustadas en el HTML inicial (normalmente <= 300)."""
    candidates: list[list[Any]] = []
    for blob in _iter_af_data_blobs(html):
        try:
            tree = json.loads(blob)
        except ValueError:
            continue
        candidates.extend(_collect_album_item_lists(tree))
    if not candidates:
        return []
    best = max(candidates, key=len)
    photos: list[AlbumPhoto] = []
    seen: set[str] = set()
    for raw in best:
        photo = _parse_album_item(raw)
        if photo is None or photo.raw_id in seen:
            continue
        seen.add(photo.raw_id)
        photos.append(photo)
    return photos


# --------------------------------------------------------------------------
# API principal
# --------------------------------------------------------------------------

def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"})
    return session


def fetch_album(
    url: str,
    session: requests.Session | None = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    max_items: int = MAX_ITEMS,
    max_pages: int = MAX_PAGES,
    pace: float = 0.15,
    sleep: Callable[[float], None] = time.sleep,
) -> AlbumScrape:
    """Lee un álbum compartido completo.

    Lanza SharedAlbumError si no se puede obtener ninguna foto. Si falla una
    página intermedia devuelve lo conseguido con ``complete=False``.
    """
    normalized = normalize_album_url(url)
    own_session = session is None
    session = session or make_session()
    try:
        try:
            response = session.get(normalized, timeout=timeout, allow_redirects=True)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise SharedAlbumError(f"No se pudo abrir el álbum: {exc}") from exc
        final_url = str(response.url)
        html = response.text
        if "html" not in response.headers.get("Content-Type", "").lower() and "<html" not in html[:500].lower():
            raise SharedAlbumError("El enlace no devolvió una página de Google Fotos")

        keys = _keys_from_url(final_url) or _extract_keys_from_html(html)
        if keys is None:
            raise SharedAlbumError(
                "No se encontró el álbum. Comprueba que el enlace sea público "
                "(Compartir → Crear enlace) y vuelve a intentarlo."
            )
        title_tag, og_title = _extract_titles(html)

        items: list[AlbumPhoto] = []
        seen: set[str] = set()
        tokens_seen: set[str] = set()
        pages = 0
        complete = False
        warning: str | None = None
        batch_meta: dict[str, Any] = {}
        token: str | None = None

        while True:
            try:
                raw_items, next_token, meta = _fetch_album_page(session, keys, final_url, token, timeout)
            except SharedAlbumError as exc:
                if pages == 0:
                    warning = str(exc)
                else:
                    warning = f"Se cortó la paginación en la página {pages + 1}: {exc}"
                break
            pages += 1
            if meta and not batch_meta:
                batch_meta = _album_meta_from_batch(meta)
            new_count = 0
            for raw in raw_items:
                photo = _parse_album_item(raw)
                if photo is None or photo.raw_id in seen:
                    continue
                seen.add(photo.raw_id)
                items.append(photo)
                new_count += 1
            if not next_token:
                complete = True
                break
            if next_token in tokens_seen or new_count == 0:
                warning = "Google Fotos devolvió una página repetida; se muestran las fotos obtenidas."
                break
            if len(items) >= max_items:
                warning = f"El álbum supera el límite de {max_items} fotos; se muestran las primeras."
                break
            if pages >= max_pages:
                warning = f"Se alcanzó el límite de {max_pages} páginas; se muestran las fotos obtenidas."
                break
            tokens_seen.add(next_token)
            token = next_token
            if pace:
                sleep(pace)

        if not items:
            # Fallback: primeros elementos incrustados en el HTML.
            fallback = parse_album_html(html)
            if fallback:
                items = fallback[:max_items]
                seen = {p.raw_id for p in items}
                complete = len(items) < PAGE_SIZE
                pages = max(pages, 1)
                warning = warning or "Se usó el HTML inicial del álbum (sin paginación)."
        if not items:
            raise SharedAlbumError(
                warning or "El álbum no contiene fotos visibles. Asegúrate de que es público."
            )

        title = batch_meta.get("title") or title_tag or og_title or "Álbum compartido"
        meta_out: dict[str, Any] = {
            "title": title,
            "start_ms": batch_meta.get("start_ms"),
            "end_ms": batch_meta.get("end_ms"),
            "cover_url": batch_meta.get("cover_url"),
            "source_url": normalized,
            "page_url": final_url,
        }
        return AlbumScrape(
            title=title,
            album_key=keys.album_key,
            items=items,
            complete=complete,
            start_ms=meta_out["start_ms"],
            end_ms=meta_out["end_ms"],
            cover_url=meta_out["cover_url"],
            pages=pages,
            warning=warning,
        )
    finally:
        if own_session:
            session.close()
