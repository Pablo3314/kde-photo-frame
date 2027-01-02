"""Lógica del servicio: álbumes compartidos, Picker, sincronización y estado."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Any, Callable

import requests

from . import __version__, APP_ID, APP_NAME
from .config import ConfigError, ConfigManager
from .imagecache import ImageCache
from .paths import Paths
from .providers import google_web
from .providers import picker as picker_mod
from .providers import shared_album
from .providers.google_web import (
    GoogleWebAuthError,
    GoogleWebCancelled,
    GoogleWebClient,
    GoogleWebError,
)
from .providers.picker import (
    PickerAuthError,
    PickerClient,
    PickerError,
    extension_for_mime,
    parse_duration,
    parse_rfc3339,
    picker_photo_id,
)
from .store import Library
from .weather import WeatherService, locate_by_ip


LOGGER = logging.getLogger("photoframe.service")

SCHEDULER_TICK_SECONDS = 30.0
WEB_ALBUM_ID = "google_web"
WEB_ALBUM_TITLE = "Google Fotos"


class ServiceError(Exception):
    """Error con código HTTP asociado para la API."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


class _Cancelled(Exception):
    pass


IDLE_JOB: dict[str, Any] = {
    "state": "idle",
    "message": "",
    "auth_url": None,
    "picker_url": None,
    "total": 0,
    "imported": 0,
    "skipped": 0,
    "failures": 0,
    "started_at": None,
    "finished_at": None,
}


def _sha(text: str, length: int) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:length]


class PhotoFrameService:
    def __init__(
        self,
        paths: Paths | None = None,
        *,
        config_manager: ConfigManager | None = None,
        library: Library | None = None,
        session: requests.Session | None = None,
        opener: Callable[[str], Any] | None = None,
        frame_launcher: Callable[[list[str]], Any] | None = None,
        web_login_launcher: Callable[[list[str]], Any] | None = None,
    ):
        self.paths = paths or Paths.default()
        self.paths.ensure()
        self.config = config_manager or ConfigManager(self.paths.config_file)
        self.library = library or Library(self.paths.library_file, self.paths.library_dir)
        self._session = session or shared_album.make_session()
        self._open_browser: Callable[[str], Any] = opener if opener is not None else webbrowser.open
        self._frame_launcher = frame_launcher
        self._web_login_launcher = web_login_launcher
        self._weather = WeatherService(self.config, session=self._session)

        self._sync_lock = threading.Lock()
        self._status_lock = threading.Lock()
        self._sync_status: dict[str, Any] = {
            "running": False,
            "started_at": None,
            "finished_at": None,
            "message": "",
            "errors": {},
        }
        self._resync_lock = threading.Lock()
        self._last_error_resync: dict[str, float] = {}
        self._image_cache: ImageCache | None = None
        self._image_cache_key: tuple | None = None

        self._job_lock = threading.RLock()
        self._picker_job: dict[str, Any] = copy.deepcopy(IDLE_JOB)
        self._picker_thread: threading.Thread | None = None
        self._picker_cancel = threading.Event()
        self._oauth_event: threading.Event | None = None
        self._oauth_result: dict[str, Any] | None = None
        self._oauth_state: str | None = None
        self._frame_proc: subprocess.Popen | None = None
        self._web_login_proc: subprocess.Popen | None = None

        self._web_state_lock = threading.Lock()
        self._web_start_lock = threading.Lock()
        self._web_sync_running = False
        self._web_sync_thread: threading.Thread | None = None

        self._update_lock = threading.Lock()
        self._update_state: dict[str, Any] = {
            "current_version": __version__,
            "latest_version": __version__,
            "tag": None,
            "update_available": False,
            "checked_at": None,
            "release_url": "https://github.com/Pablo3314/kde-photo-frame/releases",
            "tarball_url": None,
            "notes": "",
            "updating": False,
            "last_error": None,
        }
        self._web_sync_cancel: threading.Event | None = None
        self._web_progress: dict[str, int] = {"found": 0, "pages": 0}
        self._web_generation = 0

        self._scheduler_lock = threading.Lock()
        self._scheduler_stop = threading.Event()
        self._scheduler_thread: threading.Thread | None = None

    # ================================================================ config
    @property
    def port(self) -> int:
        return int(self.config.data["server"]["port"])

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _appearance_bundle(self) -> tuple[dict[str, Any], str]:
        appearance = self.config.data["appearance"]
        rev = _sha(json.dumps(appearance, sort_keys=True), 10)
        return appearance, rev

    def public_config(self) -> dict[str, Any]:
        cfg = self.config.data
        picker_cfg = cfg["picker"]
        return {
            "appearance": cfg["appearance"],
            "appearance_rev": self._appearance_bundle()[1],
            "weather": cfg["weather"],
            "weather_rev": _sha(json.dumps(cfg["weather"], sort_keys=True), 10),
            "sync": cfg["sync"],
            "cache": cfg["cache"],
            "updates": cfg["updates"],
            "picker": {
                "client_id": picker_cfg["client_id"],
                "has_client": bool(picker_cfg["client_id"] and picker_cfg["client_secret"]),
                "has_client_secret": bool(picker_cfg["client_secret"]),
            },
            "server": cfg["server"],
            "version": __version__,
        }

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(patch, dict):
            raise ServiceError("Se esperaba un objeto JSON")
        allowed = {"appearance", "weather", "sync", "cache", "picker", "updates"}
        clean: dict[str, Any] = {}
        for key, value in patch.items():
            if key not in allowed:
                raise ServiceError(f"Sección de configuración no permitida: {key}")
            if not isinstance(value, dict):
                raise ServiceError(f"La sección '{key}' debe ser un objeto")
            clean[key] = copy.deepcopy(value)
        if "picker" in clean:
            picker_patch = clean["picker"]
            # Un secreto vacío significa "no cambiar el que ya está guardado".
            if picker_patch.get("client_secret") == "":
                picker_patch.pop("client_secret", None)
            # Si se cambia el client_id sin escribir secreto, las credenciales
            # guardadas dejan de ser válidas: exigimos ambos.
            current = self.config.data["picker"]
            new_id = picker_patch.get("client_id")
            if new_id is not None and new_id != current["client_id"] and not picker_patch.get("client_secret"):
                raise ServiceError(
                    "Al cambiar el ID de cliente también debes introducir el secreto de cliente."
                )
        try:
            self.config.update(clean)
        except ConfigError as exc:
            raise ServiceError(str(exc), 400) from exc
        except OSError as exc:
            raise ServiceError(f"No se pudo guardar la configuración: {exc}", 500) from exc
        self._image_cache = None  # por si cambió max_mb
        return self.public_config()

    # ================================================================ estado
    def _album_id_for(self, normalized_url: str) -> str:
        return "alb_" + _sha(normalized_url, 12)

    def list_albums(self) -> list[dict[str, Any]]:
        cfg_albums = self.config.data["albums"]
        result: list[dict[str, Any]] = []
        for album in cfg_albums:
            aid = album.get("id") or self._album_id_for(album["url"])
            meta = self.library.album_meta(aid) or {}
            result.append(
                {
                    "id": aid,
                    "url": album["url"],
                    "added_at": album.get("added_at"),
                    "title": meta.get("title") or "Álbum compartido",
                    "photo_count": self.library.count_album(aid),
                    "last_sync": meta.get("last_sync"),
                    "last_attempt": meta.get("last_attempt"),
                    "last_error": meta.get("last_error"),
                    "start_ms": meta.get("start_ms"),
                    "end_ms": meta.get("end_ms"),
                    "warning": meta.get("warning"),
                    "synced": bool(meta.get("last_sync")),
                }
            )
        return result

    def _picker_summary(self) -> dict[str, Any]:
        cfg = self.config.data["picker"]
        client = self._make_picker_client()
        return {
            "has_client": client.has_client,
            "connected": client.connected,
            "imported": self.library.count("picker"),
        }

    def state(self) -> dict[str, Any]:
        appearance, rev = self._appearance_bundle()
        albums = self.list_albums()
        last_syncs = [a["last_sync"] for a in albums if a.get("last_sync")]
        with self._status_lock:
            sync = copy.deepcopy(self._sync_status)
        picker_summary = self._picker_summary()
        with self._job_lock:
            job = copy.deepcopy(self._picker_job)
        weather_cfg = self.config.data["weather"]
        weather_rev = _sha(json.dumps(weather_cfg, sort_keys=True), 10)
        web = self.web_overview()
        return {
            "ok": True,
            "weather_rev": weather_rev,
            "app": APP_NAME,
            "version": __version__,
            "photos": self.library.count(),
            "shared_photos": self.library.count("shared"),
            "picker_photos": self.library.count("picker"),
            "web_photos": self.library.count("google_web"),
            "web": web,
            "library_revision": self.library.revision,
            "library_updated_at": self.library.updated_at,
            "last_sync": max(last_syncs) if last_syncs else None,
            "albums": albums,
            "picker": {**picker_summary, "job": job},
            "sync": sync,
            "has_photos": self.library.count() > 0,
            "weather_enabled": bool(weather_cfg.get("enabled")),
            "weather_configured": bool(
                weather_cfg.get("enabled")
                and weather_cfg.get("latitude") is not None
                and weather_cfg.get("longitude") is not None
            ),
            "appearance": appearance,
            "appearance_rev": rev,
            "backend_url": self.base_url,
        }

    def slideshow(self) -> dict[str, Any]:
        appearance, rev = self._appearance_bundle()
        photos = self.library.slideshow_photos()
        return {
            "photos": photos,
            "total": len(photos),
            "revision": self.library.revision,
            "appearance": appearance,
            "appearance_rev": rev,
        }

    # ============================================================== álbumes
    def add_album(self, url: str, *, start_sync: bool = True) -> dict[str, Any]:
        try:
            normalized = shared_album.normalize_album_url(url)
        except shared_album.SharedAlbumError as exc:
            raise ServiceError(str(exc), 400) from exc
        aid = self._album_id_for(normalized)
        existing = {a.get("id"): a for a in self.config.data["albums"]}
        if any(a.get("url") == normalized for a in existing.values()):
            raise ServiceError("Ese álbum ya está añadido.", 409)

        def _add(cfg: dict[str, Any]) -> None:
            cfg["albums"].append({"id": aid, "url": normalized, "added_at": time.time()})

        try:
            self.config.mutate(_add)
        except (ConfigError, OSError) as exc:
            raise ServiceError(f"No se pudo guardar el álbum: {exc}", 500) from exc
        if start_sync:
            self.start_sync()
        return next(a for a in self.list_albums() if a["id"] == aid)

    def remove_album(self, album_id: str) -> dict[str, Any]:
        ids = {a.get("id") or self._album_id_for(a["url"]) for a in self.config.data["albums"]}
        if album_id not in ids:
            raise ServiceError("Álbum no encontrado", 404)

        def _remove(cfg: dict[str, Any]) -> None:
            cfg["albums"] = [
                a for a in cfg["albums"] if (a.get("id") or self._album_id_for(a["url"])) != album_id
            ]

        self.config.mutate(_remove)
        removed = self.library.remove_album(album_id)
        self._last_error_resync.pop(album_id, None)
        return {"removed": True, "photos_removed": removed}

    def _shared_record(self, album_id: str, title: str, item: shared_album.AlbumPhoto) -> dict[str, Any]:
        return {
            "id": "sh_" + _sha(f"{album_id}:{item.raw_id}", 24),
            "provider": "shared",
            "album_id": album_id,
            "album": title,
            "base_url": item.base_url,
            "width": item.width,
            "height": item.height,
            "date": item.captured_ms,
        }

    def _sync_album_locked(self, album_id: str) -> dict[str, Any]:
        """Sincroniza un álbum. El llamador debe tener ``self._sync_lock``."""
        album = next(
            (a for a in self.config.data["albums"] if (a.get("id") or self._album_id_for(a["url"])) == album_id),
            None,
        )
        if album is None:
            raise ServiceError("Álbum no encontrado", 404)
        now = time.time()
        try:
            scrape = shared_album.fetch_album(album["url"], session=self._session)
        except shared_album.SharedAlbumError as exc:
            self.library.set_album_meta(
                album_id, last_error=str(exc), last_attempt=now, source_url=album["url"]
            )
            raise
        title = scrape.title or "Álbum compartido"
        records = [self._shared_record(album_id, title, item) for item in scrape.items]
        previous_meta = self.library.album_meta(album_id) or {}
        album_meta = {
            "title": title,
            "source_url": album["url"],
            "start_ms": scrape.start_ms if scrape.start_ms is not None else previous_meta.get("start_ms"),
            "end_ms": scrape.end_ms if scrape.end_ms is not None else previous_meta.get("end_ms"),
            "cover_url": scrape.cover_url or previous_meta.get("cover_url"),
            "last_sync": now,
            "last_attempt": now,
            "last_error": None,
            "complete": scrape.complete,
            "warning": scrape.warning,
            "pages": scrape.pages,
        }
        counts = self.library.replace_album(album_id, album_meta, records, complete=scrape.complete)
        return {
            "album_id": album_id,
            "title": title,
            "photos": len(records),
            "complete": scrape.complete,
            "warning": scrape.warning,
            "pages": scrape.pages,
            **counts,
        }

    def sync_album(self, album_id: str) -> dict[str, Any]:
        with self._sync_lock:
            return self._sync_album_locked(album_id)

    def _sync_all_locked(self) -> dict[str, Any]:
        started = time.time()
        with self._status_lock:
            self._sync_status = {
                "running": True,
                "started_at": started,
                "finished_at": None,
                "message": "Sincronizando álbumes…",
                "errors": {},
            }
        results: dict[str, Any] = {}
        errors: dict[str, str] = {}
        albums = self.config.data["albums"]
        try:
            for album in albums:
                aid = album.get("id") or self._album_id_for(album["url"])
                try:
                    results[aid] = self._sync_album_locked(aid)
                except Exception as exc:
                    errors[aid] = str(exc)
            if google_web.load_session_file(self.paths.web_session_file) is not None:
                try:
                    results[WEB_ALBUM_ID] = self._sync_web_locked()
                except Exception as exc:
                    errors[WEB_ALBUM_ID] = str(exc)
        finally:
            with self._status_lock:
                self._sync_status = {
                    "running": False,
                    "started_at": started,
                    "finished_at": time.time(),
                    "message": ("Sincronización completada." if not errors else "Sincronización completada con errores."),
                    "errors": errors,
                }
            self._sync_lock.release()
        return {"ok": not errors, "albums": results, "errors": errors, "photos": self.library.count()}

    def sync_all(self) -> dict[str, Any]:
        """Sincroniza todos los álbumes de forma síncrona."""
        self._sync_lock.acquire()
        try:
            return self._sync_all_locked()
        except Exception:
            # _sync_all_locked libera el lock en su finally; si falló antes de
            # entrar (p. ej. acquire), nos aseguramos de no dejarlo tomado.
            try:
                self._sync_lock.release()
            except RuntimeError:
                pass
            raise

    def start_sync(self) -> bool:
        """Lanza la sincronización en segundo plano si no hay otra en curso."""
        if not self._sync_lock.acquire(blocking=False):
            return False
        try:
            thread = threading.Thread(target=self._sync_all_locked, name="photoframe-sync", daemon=True)
            thread.start()
        except Exception:
            self._sync_lock.release()
            raise
        return True

    def sync_album_async(self, album_id: str) -> bool:
        """Sincroniza un único álbum en segundo plano (sin bloquear la API)."""
        exists = any(
            (a.get("id") or self._album_id_for(a["url"])) == album_id for a in self.config.data["albums"]
        )
        if not exists:
            raise ServiceError("Álbum no encontrado", 404)
        if not self._sync_lock.acquire(blocking=False):
            return False
        with self._status_lock:
            self._sync_status = {
                "running": True,
                "started_at": time.time(),
                "finished_at": None,
                "message": "Sincronizando álbum…",
                "errors": {},
            }
        started = time.time()
        try:
            thread = threading.Thread(
                target=self._sync_one_background, args=(album_id, started), name="photoframe-sync-album", daemon=True
            )
            thread.start()
        except Exception:
            self._sync_lock.release()
            raise
        return True

    def _sync_one_background(self, album_id: str, started: float) -> None:
        errors: dict[str, str] = {}
        try:
            self._sync_album_locked(album_id)
        except Exception as exc:
            errors[album_id] = str(exc)
        finally:
            with self._status_lock:
                self._sync_status = {
                    "running": False,
                    "started_at": started,
                    "finished_at": time.time(),
                    "message": "Sincronización completada." if not errors else "Sincronización completada con errores.",
                    "errors": errors,
                }
            try:
                self._sync_lock.release()
            except RuntimeError:
                pass

    # ----------------------------------------------------- sincronización periódica
    def start_scheduler(self) -> None:
        """Arranca el hilo que resincroniza los álbumes cada cierto tiempo.

        Solo lo usa el servidor real (``serve_forever``); las pruebas y la CLI
        pueden llamar a ``sync``/``sync_all`` sin hilos de fondo.
        """
        with self._scheduler_lock:
            if self._scheduler_thread is not None and self._scheduler_thread.is_alive():
                return
            self._scheduler_stop.clear()
            thread = threading.Thread(target=self._scheduler_loop, name="photoframe-scheduler", daemon=True)
            self._scheduler_thread = thread
            thread.start()

    def stop_scheduler(self) -> None:
        self._scheduler_stop.set()

    def _scheduler_loop(self) -> None:
        # Pequeña espera inicial para no competir con el arranque del servidor.
        if self._scheduler_stop.wait(2.0):
            return
        while not self._scheduler_stop.is_set():
            try:
                self._maybe_periodic_sync()
            except Exception:  # noqa: BLE001 - el planificador nunca debe caerse
                LOGGER.exception("Error en la sincronización periódica")
            if self._scheduler_stop.wait(SCHEDULER_TICK_SECONDS):
                break

    def _maybe_periodic_sync(self) -> bool:
        """Lanza una sincronización si algún álbum o el modo web lleva demasiado sin intentarse."""
        albums = self.config.data["albums"]
        has_web = google_web.load_session_file(self.paths.web_session_file) is not None
        if not albums and not has_web:
            return False
        interval = float(self.config.data["sync"]["interval_minutes"]) * 60.0
        now = time.time()
        targets: list[tuple[str, float]] = []
        for album in albums:
            aid = album.get("id") or self._album_id_for(album["url"])
            meta = self.library.album_meta(aid) or {}
            targets.append((aid, float(meta.get("last_attempt") or meta.get("last_sync") or 0.0)))
        if has_web:
            meta = self.library.album_meta(WEB_ALBUM_ID) or {}
            targets.append(
                (WEB_ALBUM_ID, float(meta.get("last_attempt") or meta.get("last_sync") or 0.0))
            )
        for target_id, stamp in targets:
            if stamp <= 0.0 or now - stamp >= interval:
                if self.start_sync():
                    LOGGER.info("Sincronización periódica iniciada (%s)", target_id)
                    return True
                return False  # ya hay una sincronización en curso
        return False

    def _resync_on_image_error(self, photo: dict[str, Any]) -> dict[str, Any] | None:
        """Callback de ImageCache: re-sincroniza el álbum si una URL caducó."""
        album_id = photo.get("album_id")
        if not album_id:
            return None
        now = time.time()
        is_web = photo.get("provider") == "google_web" or album_id == WEB_ALBUM_ID
        with self._resync_lock:
            last = self._last_error_resync.get(album_id, 0.0)
            if now - last < 30:
                return self.library.get(photo["id"])
            if not self._sync_lock.acquire(blocking=False):
                return self.library.get(photo["id"])
            self._last_error_resync[album_id] = now
            try:
                if is_web:
                    self._sync_web_locked()
                else:
                    self._sync_album_locked(album_id)
            except Exception:
                pass
            finally:
                try:
                    self._sync_lock.release()
                except RuntimeError:
                    pass
        return self.library.get(photo["id"])

    @property
    def image_cache(self) -> ImageCache:
        max_mb = int(self.config.data["cache"]["max_mb"])
        key = (str(self.paths.cache_dir), max_mb)
        cache = self._image_cache
        if cache is None or self._image_cache_key != key:
            cache = ImageCache(
                self.paths.cache_dir,
                self.paths.library_dir,
                max_mb=max_mb,
                on_remote_error=self._resync_on_image_error,
            )
            session = google_web.load_session_file(self.paths.web_session_file)
            if session is not None:
                cache.set_web_cookies(session["cookies"])
                cache.set_web_cookie_header(google_web.cookie_header(session["cookies"]))
            self._image_cache = cache
            self._image_cache_key = key
        return cache

    # ================================================================ clima
    def get_weather(self, force: bool = False) -> dict[str, Any]:
        return self._weather.get(force=force)

    def locate_weather(self) -> dict[str, Any]:
        try:
            return locate_by_ip(self._session)
        except Exception as exc:
            raise ServiceError(str(exc), 502) from exc

    # ================================================================ picker
    def _redirect_uri(self) -> str:
        return f"{self.base_url}/oauth/callback"

    def _make_picker_client(self) -> PickerClient:
        cfg = self.config.data["picker"]
        return PickerClient(
            cfg["client_id"],
            cfg["client_secret"],
            self.paths.credentials_file,
            redirect_uri=self._redirect_uri(),
            opener=self._open_browser,
        )

    def picker_job(self) -> dict[str, Any]:
        with self._job_lock:
            return copy.deepcopy(self._picker_job)

    def picker_overview(self) -> dict[str, Any]:
        return {"picker": self._picker_summary(), "job": self.picker_job()}

    def start_picker_job(self) -> dict[str, Any]:
        with self._job_lock:
            thread = self._picker_thread
            if thread is not None and thread.is_alive():
                raise ServiceError("Ya hay una selección de fotos en curso.", 409)
            client = self._make_picker_client()
            if not client.has_client:
                raise ServiceError(
                    "Antes de conectar con Google Fotos debes guardar el ID de cliente y el "
                    "secreto de OAuth de tu proyecto de Google Cloud.",
                    400,
                )
            cancel = threading.Event()
            job = copy.deepcopy(IDLE_JOB)
            job.update({"state": "starting", "message": "Iniciando conexión con Google Fotos…", "started_at": time.time()})
            self._picker_cancel = cancel
            self._picker_job = job
            self._oauth_event = None
            self._oauth_result = None
            self._oauth_state = None
            thread = threading.Thread(
                target=self._run_picker_job, args=(job, client, cancel), name="photoframe-picker", daemon=True
            )
            self._picker_thread = thread
            thread.start()
            return copy.deepcopy(job)

    def _update_job(self, job: dict[str, Any], **fields: Any) -> None:
        with self._job_lock:
            job.update(fields)

    def cancel_picker_job(self) -> dict[str, Any]:
        with self._job_lock:
            self._picker_cancel.set()
            event = self._oauth_event
            if event is not None:
                event.set()
        return self.picker_job()

    def disconnect_picker(self) -> dict[str, Any]:
        with self._job_lock:
            thread = self._picker_thread
            if thread is not None and thread.is_alive():
                raise ServiceError("No se puede desconectar mientras hay una selección en curso.", 409)
        self._make_picker_client().disconnect()
        return self._picker_summary()

    def clear_picker_photos(self) -> dict[str, Any]:
        with self._job_lock:
            thread = self._picker_thread
            if thread is not None and thread.is_alive():
                raise ServiceError("No se pueden borrar las fotos mientras hay una importación en curso.", 409)
        files = self.library.clear_picker_photos()
        removed = 0
        for name in files:
            candidate = (self.paths.library_dir / Path(name).name).resolve()
            if candidate.parent == self.paths.library_dir.resolve():
                try:
                    candidate.unlink(missing_ok=True)
                    removed += 1
                except OSError:
                    pass
        return {"removed": len(files), "files_deleted": removed}

    def handle_oauth_callback(self, params: dict[str, str]) -> tuple[bool, str]:
        """Procesa el redirect de OAuth. Devuelve (ok, mensaje para el usuario)."""
        state = params.get("state") or ""
        with self._job_lock:
            expected = self._oauth_state
            event = self._oauth_event
            if not expected or not event or not secrets.compare_digest(state, expected):
                return False, "El estado de la autorización no es válido o ha caducado."
            if params.get("error"):
                self._oauth_result = {"error": params.get("error")}
                message = "Has cancelado o denegado el acceso a Google Fotos."
            elif params.get("code"):
                self._oauth_result = {"code": params["code"]}
                message = "Autorización recibida. Ya puedes cerrar esta pestaña y volver al asistente."
            else:
                self._oauth_result = {"error": "missing_code"}
                message = "Google no devolvió ningún código de autorización."
            event.set()
            return True, message

    def _run_picker_job(self, job: dict[str, Any], client: PickerClient, cancel: threading.Event) -> None:
        session_id: str | None = None
        try:
            # 1) OAuth (sólo si no hay refresh token guardado)
            if not client.connected:
                state = secrets.token_urlsafe(24)
                event = threading.Event()
                with self._job_lock:
                    self._oauth_state = state
                    self._oauth_event = event
                    self._oauth_result = None
                auth_url = client.build_auth_url(state)
                self._update_job(
                    job,
                    state="awaiting_oauth",
                    auth_url=auth_url,
                    message="Autoriza el acceso a Google Fotos en la ventana del navegador.",
                )
                try:
                    self._open_browser(auth_url)
                except Exception:
                    pass
                deadline = time.time() + 600
                while not event.wait(0.5):
                    if cancel.is_set():
                        raise _Cancelled()
                    if time.time() > deadline:
                        raise PickerError("Se agotó el tiempo para autorizar el acceso. Inténtalo de nuevo.")
                if cancel.is_set():
                    raise _Cancelled()
                with self._job_lock:
                    result = self._oauth_result or {}
                    self._oauth_state = None
                    self._oauth_result = None
                    self._oauth_event = None
                if result.get("error"):
                    raise PickerError(
                        "Google denegó el acceso o cancelaste la autorización. Inténtalo de nuevo."
                    )
                if not result.get("code"):
                    raise PickerError("No se recibió el código de autorización de Google.")
                self._update_job(job, state="authorizing", message="Autorización recibida; obteniendo acceso…", auth_url=None)
                client.exchange_code(result["code"])
            if cancel.is_set():
                raise _Cancelled()

            # 2) Crear sesión de selección
            self._update_job(job, state="creating", message="Creando la sesión de selección en Google Fotos…")
            session = client.create_session()
            session_id = session["id"]
            picker_url = session["pickerUri"]
            self._update_job(
                job,
                state="awaiting_pick",
                picker_url=picker_url,
                message="Elige las fotos en la ventana de Google Fotos y pulsa «Listo».",
            )
            try:
                self._open_browser(picker_url)
            except Exception:
                pass

            # 3) Polling hasta que el usuario termine
            poll_cfg = session.get("pollingConfig") or {}
            interval = max(1.0, parse_duration(poll_cfg.get("pollInterval"), 5.0))
            timeout_s = parse_duration(poll_cfg.get("timeoutIn"), 1800.0)
            if timeout_s <= 0:
                timeout_s = 1800.0
            started_poll = time.time()
            consecutive_errors = 0
            while True:
                if cancel.is_set():
                    raise _Cancelled()
                try:
                    status = client.get_session(session_id)
                    consecutive_errors = 0
                except PickerAuthError:
                    raise
                except PickerError:
                    consecutive_errors += 1
                    if consecutive_errors >= 6:
                        raise
                    status = None
                if isinstance(status, dict) and status.get("mediaItemsSet"):
                    break
                expires = parse_rfc3339(status.get("expireTime")) if isinstance(status, dict) else None
                if (expires is not None and time.time() >= expires - 1) or (
                    time.time() - started_poll > timeout_s + 60
                ):
                    raise PickerError("La sesión de selección caducó. Inténtalo de nuevo.")
                if cancel.wait(interval):
                    raise _Cancelled()

            # 4) Listar y descargar fotos
            self._update_job(job, state="importing", message="Descargando las fotos seleccionadas…")
            items = client.list_media_items(session_id)
            photo_items: list[dict[str, Any]] = []
            skipped = 0
            for item in items:
                mf = item.get("mediaFile") or {}
                mime = str(mf.get("mimeType") or "")
                if str(item.get("type") or "") == "VIDEO" or not mime.startswith("image/"):
                    skipped += 1
                    continue
                if not item.get("id") or not mf.get("baseUrl"):
                    skipped += 1
                    continue
                photo_items.append(item)
            total = len(photo_items)
            self._update_job(job, total=total, skipped=skipped, imported=0, failures=0)
            imported = 0
            failures = 0
            batch: list[dict[str, Any]] = []
            for index, item in enumerate(photo_items):
                if cancel.is_set():
                    raise _Cancelled()
                mf = item["mediaFile"]
                mime = str(mf.get("mimeType") or "image/jpeg")
                try:
                    data, content_type = client.download_media(mf["baseUrl"])
                except PickerAuthError:
                    raise
                except PickerError:
                    failures += 1
                    self._update_job(job, failures=failures, message=f"Descargando fotos… ({index + 1}/{total})")
                    continue
                pid = picker_photo_id(str(item["id"]))
                ext = extension_for_mime(mime or content_type)
                filename = f"{pid}.{ext}"
                self._write_picker_file(filename, data)
                meta = mf.get("mediaFileMetadata") or {}
                created = parse_rfc3339(item.get("createTime"))
                record = {
                    "id": pid,
                    "provider": "picker",
                    "local_file": filename,
                    "album": "Google Fotos",
                    "width": meta.get("width") if isinstance(meta.get("width"), int) else None,
                    "height": meta.get("height") if isinstance(meta.get("height"), int) else None,
                    "date": int(created * 1000) if created is not None else None,
                    "mime": mime or content_type,
                }
                batch.append(record)
                imported += 1
                if len(batch) >= 8:
                    self.library.upsert_picker_photos(batch)
                    batch = []
                self._update_job(
                    job,
                    imported=imported,
                    message=f"Descargando fotos… ({index + 1}/{total})",
                )
            if batch:
                self.library.upsert_picker_photos(batch)
            if imported == 0 and failures > 0:
                raise PickerError("No se pudo descargar ninguna de las fotos seleccionadas.")
            message = f"Se importaron {imported} foto{'s' if imported != 1 else ''}."
            if skipped:
                message += f" Se omitieron {skipped} vídeo(s) o elemento(s) no compatibles."
            if failures:
                message += f" {failures} foto(s) no se pudieron descargar."
            self._update_job(
                job,
                state="done",
                message=message,
                picker_url=None,
                finished_at=time.time(),
                imported=imported,
                skipped=skipped,
                failures=failures,
                total=total,
            )
        except _Cancelled:
            self._update_job(
                job, state="error", message="Selección cancelada.", finished_at=time.time(), picker_url=None
            )
        except PickerAuthError as exc:
            try:
                client.disconnect()
            except Exception:
                pass
            self._update_job(
                job, state="error", message=str(exc), finished_at=time.time(), picker_url=None
            )
        except PickerError as exc:
            self._update_job(
                job, state="error", message=str(exc), finished_at=time.time(), picker_url=None
            )
        except Exception as exc:  # noqa: BLE001 - el job nunca debe tumbar el servicio
            self._update_job(
                job,
                state="error",
                message=f"Error inesperado durante la importación: {exc}",
                finished_at=time.time(),
                picker_url=None,
            )
        finally:
            if session_id:
                client.delete_session(session_id)
            with self._job_lock:
                self._oauth_state = None
                self._oauth_event = None
                self._oauth_result = None
                self._picker_thread = None

    def _write_picker_file(self, filename: str, data: bytes) -> None:
        self.paths.library_dir.mkdir(parents=True, exist_ok=True)
        target = self.paths.library_dir / filename
        tmp = self.paths.library_dir / f".{filename}.{uuid.uuid4().hex}.tmp"
        tmp.write_bytes(data)
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass

    # ============================================================== modo web
    def _make_web_client(self) -> GoogleWebClient:
        session = google_web.load_session_file(self.paths.web_session_file)
        if session is None:
            raise GoogleWebAuthError(
                "No hay ninguna sesión iniciada en Google Fotos. Pulsa «Iniciar sesión»."
            )
        user_agent = session.get("user_agent")

        def _persist(updated_cookies: list[dict[str, Any]]) -> None:
            try:
                saved = google_web.save_session_file(
                    self.paths.web_session_file, updated_cookies, user_agent
                )
            except Exception:  # noqa: BLE001
                return
            if self._image_cache is not None:
                self._image_cache.set_web_cookies(saved["cookies"])
                self._image_cache.set_web_cookie_header(google_web.cookie_header(saved["cookies"]))

        return GoogleWebClient(
            session["cookies"],
            user_agent=user_agent,
            on_cookies_updated=_persist,
        )

    def _login_window_open(self) -> bool:
        proc = self._web_login_proc
        return proc is not None and proc.poll() is None

    def web_overview(self) -> dict[str, Any]:
        with self._web_state_lock:
            running = self._web_sync_running
            progress = dict(self._web_progress)
        session = google_web.load_session_file(self.paths.web_session_file)
        meta = self.library.album_meta(WEB_ALBUM_ID) or {}
        return {
            "connected": session is not None,
            "account": meta.get("account") or (session or {}).get("email"),
            "photo_count": self.library.count("google_web"),
            "last_sync": meta.get("last_sync"),
            "last_attempt": meta.get("last_attempt"),
            "last_error": meta.get("last_error"),
            "warning": meta.get("warning"),
            "complete": meta.get("complete"),
            "syncing": running,
            "progress": progress,
            "session_saved_at": session.get("saved_at") if session else None,
            "login_window_open": self._login_window_open(),
            "total_photos": self.library.count(),
        }

    def save_web_session(self, cookies: Any, user_agent: str | None = None) -> dict[str, Any]:
        """Valida y guarda las cookies de la ventana de inicio de sesión, y sincroniza."""
        try:
            session = google_web.save_session_file(
                self.paths.web_session_file, cookies, user_agent
            )
        except GoogleWebError as exc:
            raise ServiceError(str(exc), 400) from exc
        except OSError as exc:
            raise ServiceError(f"No se pudo guardar la sesión de Google Fotos: {exc}", 500) from exc
        if self._image_cache is not None:
            self._image_cache.set_web_cookies(session["cookies"])
            self._image_cache.set_web_cookie_header(google_web.cookie_header(session["cookies"]))
        meta = self.library.album_meta(WEB_ALBUM_ID)
        if meta and meta.get("last_error"):
            self.library.set_album_meta(WEB_ALBUM_ID, last_error=None)
        self._last_error_resync.pop(WEB_ALBUM_ID, None)
        self._start_web_sync()
        return self.web_overview()

    def _start_web_sync(self) -> None:
        with self._web_start_lock:
            with self._web_state_lock:
                old_thread = self._web_sync_thread
                old_cancel = self._web_sync_cancel
            if old_thread is not None and old_thread.is_alive():
                if old_cancel is not None:
                    old_cancel.set()
                old_thread.join(timeout=3.0)
                if old_thread.is_alive():
                    raise ServiceError(
                        "Ya hay una sincronización del modo web en curso. Espera a que termine.", 409
                    )
            with self._web_state_lock:
                self._web_generation += 1
                generation = self._web_generation
                cancel = threading.Event()
                self._web_sync_cancel = cancel
                self._web_progress = {"found": 0, "pages": 0}
                self._web_sync_running = True
                thread = threading.Thread(
                    target=self._run_web_sync,
                    args=(cancel, generation),
                    name="photoframe-web-sync",
                    daemon=True,
                )
                self._web_sync_thread = thread
                try:
                    thread.start()
                except Exception:
                    self._web_sync_running = False
                    self._web_sync_thread = None
                    self._web_sync_cancel = None
                    raise

    def _run_web_sync(self, cancel: threading.Event, generation: int) -> None:
        acquired = False
        try:
            # Esperamos a que termine cualquier otra sincronización, pero
            # siguiendo atentos a la cancelación (desconectar debe ser rápido).
            while not cancel.is_set():
                if self._sync_lock.acquire(timeout=0.1):
                    acquired = True
                    break
            if not acquired:
                raise GoogleWebCancelled("Sincronización cancelada.")

            def on_progress(found: int, pages: int) -> None:
                with self._web_state_lock:
                    if self._web_generation == generation:
                        self._web_progress = {"found": int(found), "pages": int(pages)}

            self._sync_web_locked(progress=on_progress, cancel=cancel)
        except GoogleWebCancelled:
            pass
        except Exception as exc:  # noqa: BLE001 - el hilo nunca debe tumbar el servicio
            LOGGER.warning("Sincronización del modo web fallida: %s", exc)
        finally:
            if acquired:
                try:
                    self._sync_lock.release()
                except RuntimeError:
                    pass
            with self._web_state_lock:
                if self._web_generation == generation:
                    self._web_sync_running = False
                    if self._web_sync_thread is threading.current_thread():
                        self._web_sync_thread = None
                    self._web_sync_cancel = None

    def _web_record(self, photo: google_web.WebPhoto) -> dict[str, Any]:
        return {
            "id": "gw_" + _sha(photo.media_key, 24),
            "provider": "google_web",
            "album_id": WEB_ALBUM_ID,
            "album": WEB_ALBUM_TITLE,
            "base_url": photo.base_url,
            "width": photo.width,
            "height": photo.height,
            "date": photo.captured_ms,
        }

    def _sync_web_locked(
        self,
        *,
        progress: Callable[[int, int], Any] | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Lee toda la biblioteca web. El llamador debe tener ``self._sync_lock``."""
        now = time.time()
        try:
            client = self._make_web_client()
            scan = client.list_photos(progress=progress, cancel=cancel)
        except GoogleWebCancelled:
            self.library.set_album_meta(WEB_ALBUM_ID, last_attempt=now)
            raise
        except Exception as exc:
            self.library.set_album_meta(WEB_ALBUM_ID, last_attempt=now, last_error=str(exc))
            raise
        records = [self._web_record(photo) for photo in scan.photos]
        previous = self.library.album_meta(WEB_ALBUM_ID) or {}
        album_meta = {
            "title": WEB_ALBUM_TITLE,
            "source": "web",
            "account": scan.email or previous.get("account"),
            "last_sync": now,
            "last_attempt": now,
            "last_error": None,
            "complete": scan.complete,
            "warning": scan.warning,
            "pages": scan.pages,
        }
        counts = self.library.replace_album(
            WEB_ALBUM_ID, album_meta, records, complete=scan.complete, provider="google_web"
        )
        return {
            "album_id": WEB_ALBUM_ID,
            "title": WEB_ALBUM_TITLE,
            "photos": len(records),
            "complete": scan.complete,
            "warning": scan.warning,
            "pages": scan.pages,
            "account": album_meta.get("account"),
            **counts,
        }

    def sync_web(self) -> dict[str, Any]:
        """Sincroniza el modo web de forma síncrona."""
        self._sync_lock.acquire()
        try:
            return self._sync_web_locked()
        finally:
            try:
                self._sync_lock.release()
            except RuntimeError:
                pass

    def start_web_sync(self) -> dict[str, Any]:
        """Lanza una resincronización del modo web en segundo plano."""
        if google_web.load_session_file(self.paths.web_session_file) is None:
            raise ServiceError("No hay ninguna sesión iniciada en Google Fotos.", 400)
        self._start_web_sync()
        return self.web_overview()

    def open_web_login(self) -> dict[str, Any]:
        """Abre la ventana QWebEngine para iniciar sesión en Google Fotos."""
        login_py = self.paths.install_root / "frame" / "weblogin.py"
        if not login_py.is_file():
            raise ServiceError(
                "No se encontró la ventana de inicio de sesión (frame/weblogin.py).", 500
            )
        if self._web_login_launcher is None:
            if self._login_window_open():
                assert self._web_login_proc is not None
                return {"started": False, "already_open": True, "pid": self._web_login_proc.pid}
        cmd = [sys.executable, str(login_py), "--backend-url", self.base_url]
        if self._web_login_launcher is not None:
            try:
                result = self._web_login_launcher(cmd)
            except OSError as exc:
                raise ServiceError(
                    f"No se pudo abrir la ventana de inicio de sesión: {exc}", 500
                ) from exc
            return {"started": True, "already_open": False, "pid": getattr(result, "pid", None)}
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.paths.install_root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=self._gui_env(),
            )
            self._web_login_proc = proc
        except OSError as exc:
            raise ServiceError(f"No se pudo abrir la ventana de inicio de sesión: {exc}", 500) from exc
        return {"started": True, "already_open": False, "pid": proc.pid}

    def disconnect_web(self) -> dict[str, Any]:
        """Cierra la sesión web: borra cookies y fotos del modo web."""
        with self._web_start_lock:
            with self._web_state_lock:
                old_thread = self._web_sync_thread
                old_cancel = self._web_sync_cancel
            if old_thread is not None and old_thread.is_alive():
                if old_cancel is not None:
                    old_cancel.set()
                old_thread.join(timeout=10.0)
                if old_thread.is_alive():
                    raise ServiceError(
                        "No se pudo detener la sincronización del modo web. Inténtalo de nuevo.", 409
                    )
            google_web.remove_session_file(self.paths.web_session_file)
            with self._web_state_lock:
                self._web_generation += 1
                self._web_sync_running = False
                self._web_sync_thread = None
                self._web_sync_cancel = None
                self._web_progress = {"found": 0, "pages": 0}
            removed = self.library.remove_album(WEB_ALBUM_ID)
            self._last_error_resync.pop(WEB_ALBUM_ID, None)
        if self._image_cache is not None:
            self._image_cache.set_web_cookies(None)
            self._image_cache.set_web_cookie_header(None)
        return {"disconnected": True, "photos_removed": removed, "web": self.web_overview()}

    # ================================================================ marco
    @staticmethod
    def _gui_env() -> dict[str, str]:
        """Construye el entorno gráfico leyendo la sesión activa desde systemd.

        Evita que las ventanas fallen en silencio si el servicio arrancó antes
        del compositor o al cambiar entre Plasma (wayland-0) e Hyprland (wayland-1).
        """
        env = dict(os.environ)
        keys = (
            "WAYLAND_DISPLAY",
            "DISPLAY",
            "XDG_CURRENT_DESKTOP",
            "XDG_SESSION_TYPE",
            "XDG_SESSION_DESKTOP",
            "HYPRLAND_INSTANCE_SIGNATURE",
            "SWAYSOCK",
            "QT_QPA_PLATFORM",
            "QT_QPA_PLATFORMTHEME",
        )
        try:
            res = subprocess.run(
                ["systemctl", "--user", "show-environment"],
                capture_output=True,
                text=True,
                timeout=3,
                check=False,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    if "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    if k in keys and v:
                        # Quitar posibles comillas simples de systemctl ($'...')
                        if v.startswith("$'") and v.endswith("'"):
                            v = v[2:-1]
                        env[k] = v
        except Exception:  # noqa: BLE001 - sin systemd seguimos con os.environ
            pass
        env.setdefault("QT_QPA_PLATFORMTHEME", "kde")
        return env

    def open_frame(self, fullscreen: bool = True) -> dict[str, Any]:
        main_py = self.paths.install_root / "frame" / "main.py"
        if not main_py.is_file():
            raise ServiceError("No se encontró el ejecutable del marco (frame/main.py).", 500)
        cmd = [sys.executable, str(main_py), "--backend-url", self.base_url]
        cmd.append("--fullscreen" if fullscreen else "--windowed")
        if self._frame_launcher is not None:
            try:
                result = self._frame_launcher(cmd)
            except OSError as exc:
                raise ServiceError(f"No se pudo abrir el marco: {exc}", 500) from exc
            return {"started": True, "pid": getattr(result, "pid", None)}
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.paths.install_root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                env=self._gui_env(),
            )
            self._frame_proc = proc
        except OSError as exc:
            raise ServiceError(f"No se pudo abrir el marco: {exc}", 500) from exc
        return {"started": True, "pid": proc.pid}

    # ======================================================= actualizaciones
    def updates_status(self) -> dict[str, Any]:
        with self._update_lock:
            snap = dict(self._update_state)
        cfg = self.config.data.get("updates", {"auto_check": True, "auto_update": False})
        return {"ok": True, **snap, "auto_check": bool(cfg.get("auto_check", True)), "auto_update": bool(cfg.get("auto_update", False))}

    def check_updates(self, *, auto_apply_if_enabled: bool = False) -> dict[str, Any]:
        from . import updater

        try:
            info = updater.check_latest_release(__version__, session=self._session)
        except updater.UpdateError as exc:
            with self._update_lock:
                self._update_state["last_error"] = str(exc)
                self._update_state["checked_at"] = time.time()
            raise ServiceError(str(exc), 502) from exc

        with self._update_lock:
            self._update_state.update(
                {
                    "current_version": info["current_version"],
                    "latest_version": info["latest_version"],
                    "tag": info["tag"],
                    "update_available": info["update_available"],
                    "checked_at": info["checked_at"],
                    "release_url": info["release_url"],
                    "tarball_url": info["tarball_url"],
                    "notes": info["notes"],
                    "last_error": None,
                }
            )
        if auto_apply_if_enabled and info["update_available"]:
            cfg = self.config.data.get("updates", {})
            if cfg.get("auto_update"):
                try:
                    self.apply_update()
                except ServiceError:
                    pass
        return self.updates_status()

    def apply_update(self) -> dict[str, Any]:
        from . import updater

        with self._update_lock:
            if self._update_state.get("updating"):
                raise ServiceError("Ya hay una actualización en curso.", 409)
            tarball_url = self._update_state.get("tarball_url")
            available = bool(self._update_state.get("update_available"))
            if not available or not tarball_url:
                raise ServiceError("No hay ninguna versión estable nueva para instalar.", 400)
            self._update_state["updating"] = True
            self._update_state["last_error"] = None

        def _worker() -> None:
            try:
                updater.install_release_tarball(str(tarball_url), session=self._session)
            except updater.UpdateError as exc:
                with self._update_lock:
                    self._update_state["last_error"] = str(exc)
            finally:
                with self._update_lock:
                    self._update_state["updating"] = False

        threading.Thread(target=_worker, name="photoframe-update", daemon=True).start()
        return self.updates_status()


# Re-export para facilitar imports en tests y CLI.
__all__ = ["PhotoFrameService", "ServiceError", "IDLE_JOB", "picker_mod"]
