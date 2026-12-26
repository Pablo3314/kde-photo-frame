"""Caché en disco de imágenes redimensionadas (JPEG) para el marco.

- Fotos Picker: se leen de su copia local y se reescalan.
- Fotos de álbum compartido: se descargan de Google con el tamaño pedido, se
  normalizan a JPEG (orientación EXIF aplicada, sin metadatos) y se guardan.
- Fotos del modo web (biblioteca completa): igual, añadiendo las cookies de la
  sesión de Google Fotos para que Google sirva la copia privada.
- La caché funciona como LRU: al superar ``max_mb`` se borran las menos usadas.
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageOps, UnidentifiedImageError

from . import BROWSER_UA

JPEG_QUALITY = 86


class ImageError(Exception):
    """No se pudo obtener o procesar la imagen."""


def _encode_jpeg(
    source: Path,
    destination: Path,
    max_edge: int,
    quality: int = JPEG_QUALITY,
    aspect: float | None = None,
) -> None:
    """Reescala (sin agrandar), aplica encuadre inteligente opcional y guarda como JPEG en RGB."""
    tmp = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        with Image.open(source) as img:
            try:
                img.seek(0)
            except Exception:
                pass
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
                background = Image.new("RGB", img.size, (16, 16, 16))
                rgba = img.convert("RGBA")
                background.paste(rgba, mask=rgba.getchannel("A"))
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")
            if aspect is not None:
                from .smartcrop import smart_crop_to_aspect

                img = smart_crop_to_aspect(img, aspect)
            img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
            img.save(tmp, "JPEG", quality=quality, optimize=True, progressive=True)
        os.replace(tmp, destination)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise ImageError(f"No se pudo procesar la imagen: {exc}") from exc


class ImageCache:
    def __init__(
        self,
        cache_dir: Path,
        library_dir: Path,
        max_mb: int = 1024,
        *,
        session: requests.Session | None = None,
        on_remote_error: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
        timeout: tuple[float, float] = (5.0, 40.0),
    ):
        self.cache_dir = Path(cache_dir)
        self.library_dir = Path(library_dir)
        self.max_bytes = int(max_mb) * 1024 * 1024
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.library_dir.mkdir(parents=True, exist_ok=True)
        self._session = session or requests.Session()
        self._session.headers.update({"User-Agent": BROWSER_UA})
        self._on_remote_error = on_remote_error
        self._timeout = timeout
        # Cookies de la sesión web (solo se envían a fotos del modo web).
        self._web_cookie_header: str | None = None
        self._web_cookies: list[dict[str, Any]] | None = None
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._size: int | None = None
        self._size_lock = threading.Lock()
        self._cleanup_tmp()

    def set_web_cookie_header(self, header: str | None) -> None:
        """Actualiza la cookie usada para descargar fotos del modo web."""
        self._web_cookie_header = header or None
        if not header:
            self._web_cookies = None

    def set_web_cookies(self, cookies: list[dict[str, Any]] | None) -> None:
        """Guarda las cookies completas de la sesión web para enviar las de cada host."""
        self._web_cookies = list(cookies) if cookies else None
        if not cookies:
            self._web_cookie_header = None

    # ------------------------------------------------------------- utilidades
    def _cleanup_tmp(self) -> None:
        cutoff = time.time() - 3600
        try:
            for entry in self.cache_dir.iterdir():
                if entry.name.endswith(".tmp") and entry.stat().st_mtime < cutoff:
                    entry.unlink(missing_ok=True)
        except OSError:
            pass

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._locks[key] = lock
            return lock

    def _base_name(self, photo_id: str, width: int, aspect: float | None = None) -> str:
        digest = hashlib.sha1(photo_id.encode("utf-8")).hexdigest()[:24]
        if aspect is not None:
            return f"{digest}_{int(width)}_a{int(round(aspect * 10))}"
        return f"{digest}_{int(width)}"

    def _paths_for(self, photo_id: str, width: int, aspect: float | None = None) -> tuple[Path, Path, Path]:
        base = self._base_name(photo_id, width, aspect=aspect)
        return (
            self.cache_dir / f"{base}.jpg",
            self.cache_dir / f"{base}.raw",
            self.cache_dir / f"{base}.raw.meta",
        )

    def _hit(self, photo_id: str, width: int, aspect: float | None = None) -> tuple[Path, str] | None:
        jpg, raw, meta = self._paths_for(photo_id, width, aspect=aspect)
        now = time.time()
        if jpg.exists():
            try:
                os.utime(jpg, (now, now))
            except OSError:
                pass
            return jpg, "image/jpeg"
        if raw.exists():
            media_type = "application/octet-stream"
            try:
                media_type = meta.read_text(encoding="utf-8").strip() or media_type
            except OSError:
                pass
            try:
                os.utime(raw, (now, now))
            except OSError:
                pass
            return raw, media_type
        return None

    # ------------------------------------------------------------- tamaño/LRU
    def _compute_size(self) -> int:
        total = 0
        try:
            for entry in self.cache_dir.iterdir():
                if entry.is_file() and not entry.name.endswith(".meta"):
                    try:
                        total += entry.stat().st_size
                    except OSError:
                        pass
        except OSError:
            pass
        return total

    def _note_write(self, size: int, protected: Path) -> None:
        with self._size_lock:
            if self._size is None:
                self._size = self._compute_size()
            else:
                self._size += size
            if self._size > self.max_bytes:
                self._evict(protected)

    def _evict(self, protected: Path) -> None:
        """Borra los ficheros menos usados recientemente hasta bajar del 90 %."""
        target = int(self.max_bytes * 0.9)
        try:
            files: list[tuple[float, int, Path]] = []
            for entry in self.cache_dir.iterdir():
                if not entry.is_file() or entry.name.endswith(".tmp"):
                    continue
                try:
                    st = entry.stat()
                except OSError:
                    continue
                files.append((st.st_mtime, st.st_size, entry))
            files.sort(key=lambda item: item[0])
            removed = 0
            for _mtime, size, entry in files:
                if self._size is not None and self._size - removed <= target:
                    break
                if entry == protected:
                    continue
                try:
                    entry.unlink()
                except OSError:
                    continue
                removed += size
            if self._size is not None:
                self._size = max(0, self._size - removed)
        except OSError:
            pass

    # ------------------------------------------------------------------ API
    def get(self, photo: dict[str, Any], width: int, aspect: float | None = None) -> tuple[Path, str]:
        """Devuelve (ruta del fichero cacheado, content-type)."""
        width = int(width)
        photo_id = photo.get("id")
        if not photo_id:
            raise ImageError("Foto inválida")
        hit = self._hit(photo_id, width, aspect=aspect)
        if hit:
            return hit

        jpg, raw, meta = self._paths_for(photo_id, width, aspect=aspect)
        lock = self._lock_for(jpg.name)
        with lock:
            hit = self._hit(photo_id, width, aspect=aspect)
            if hit:
                return hit
            if photo.get("local_file"):
                self._build_from_local(photo, width, jpg, aspect=aspect)
                self._note_write(jpg.stat().st_size, jpg)
                return jpg, "image/jpeg"
            if photo.get("base_url"):
                return self._build_from_remote(photo, width, jpg, raw, meta, aspect=aspect)
            raise ImageError("La foto no tiene origen local ni remoto")

    def _build_from_local(self, photo: dict[str, Any], width: int, jpg: Path, aspect: float | None = None) -> None:
        source = self.library_dir / str(photo["local_file"])
        if not source.is_file():
            raise ImageError("No se encuentra la copia local de la foto")
        _encode_jpeg(source, jpg, width, aspect=aspect)

    def _build_from_remote(
        self,
        photo: dict[str, Any],
        width: int,
        jpg: Path,
        raw: Path,
        meta: Path,
        aspect: float | None = None,
    ) -> tuple[Path, str]:
        data, content_type = self._download_remote(photo, width)
        tmp_src = self.cache_dir / f".{jpg.name}.{uuid.uuid4().hex}.src"
        try:
            tmp_src.write_bytes(data)
            try:
                _encode_jpeg(tmp_src, jpg, width, aspect=aspect)
            except ImageError:
                # Formato que Pillow no entiende (p. ej. HEIC): servimos los
                # bytes originales si Google dijo que eran una imagen.
                if not content_type.startswith("image/"):
                    raise
                tmp_raw = raw.with_name(f".{raw.name}.{uuid.uuid4().hex}.tmp")
                tmp_meta = meta.with_name(f".{meta.name}.{uuid.uuid4().hex}.tmp")
                tmp_raw.write_bytes(data)
                tmp_meta.write_text(content_type, encoding="utf-8")
                os.replace(tmp_raw, raw)
                os.replace(tmp_meta, meta)
                self._note_write(len(data), raw)
                return raw, content_type
            self._note_write(jpg.stat().st_size, jpg)
            return jpg, "image/jpeg"
        finally:
            try:
                tmp_src.unlink(missing_ok=True)
            except OSError:
                pass

    def _download_remote(self, photo: dict[str, Any], width: int) -> tuple[bytes, str]:
        import logging

        logger = logging.getLogger("photoframe.imagecache")
        last_error = "error desconocido"
        current = photo
        for attempt in range(2):
            base_url = current.get("base_url")
            if not isinstance(base_url, str) or not base_url.startswith("https://"):
                last_error = "URL remota inválida"
                break
            is_web = current.get("provider") == "google_web"
            # Para fotos del modo web probamos primero -k-no (como la web de Google Fotos)
            # y si Google rechaza ese sufijo caemos a variantes estándar.
            suffixes = (
                [f"=w{int(width)}-h{int(width)}-k-no", f"=w{int(width)}-h{int(width)}-no", f"=w{int(width)}-h{int(width)}"]
                if is_web
                else [f"=w{int(width)}-h{int(width)}"]
            )
            headers: dict[str, str] | None = None
            if is_web:
                from urllib.parse import urlsplit

                from .providers import google_web

                host = urlsplit(base_url).hostname or ""
                headers = {
                    "Referer": "https://photos.google.com/",
                    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                }
                cookie_hdr = (
                    google_web.image_cookie_header(self._web_cookies, host)
                    if self._web_cookies
                    else self._web_cookie_header
                )
                if cookie_hdr:
                    headers["Cookie"] = cookie_hdr
            for suffix in suffixes:
                url = f"{base_url}{suffix}"
                try:
                    if headers:
                        response = self._session.get(url, timeout=self._timeout, headers=headers)
                    else:
                        response = self._session.get(url, timeout=self._timeout)
                except requests.RequestException as exc:
                    last_error = str(exc)
                    response = None
                if response is not None:
                    if response.status_code == 200 and response.content:
                        content_type = (
                            response.headers.get("Content-Type", "image/jpeg")
                            .split(";")[0]
                            .strip()
                            .lower()
                        )
                        if not content_type.startswith("image/") and not content_type.startswith(
                            "application/octet-stream"
                        ):
                            last_error = f"tipo de contenido inesperado: {content_type}"
                            logger.warning("Imagen %s devolvió %s (sufijo=%s)", current.get("id"), last_error, suffix)
                        else:
                            return response.content, content_type
                    else:
                        last_error = f"HTTP {response.status_code}"
                        logger.warning("Imagen %s falló con %s (sufijo=%s)", current.get("id"), last_error, suffix)
            # La URL puede haber caducado (Google las rota): pedimos al
            # servicio que resincronice el álbum y nos dé una URL nueva.
            if attempt == 0 and self._on_remote_error is not None:
                try:
                    refreshed = self._on_remote_error(current)
                except Exception:
                    refreshed = None
                if refreshed and refreshed.get("base_url") and refreshed.get("base_url") != base_url:
                    current = refreshed
                    continue
            break
        raise ImageError(f"No se pudo descargar la foto: {last_error}")
