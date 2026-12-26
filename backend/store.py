"""Biblioteca local de fotos (library.json).

Guarda metadatos de las fotos aportadas por cada proveedor:
  * ``shared``: álbumes públicos de Google Fotos (sólo URL remota + metadatos).
  * ``picker``: fotos importadas con la API oficial Picker (copia local).
  * ``google_web``: fotos de la biblioteca completa vía sesión web de Google Fotos
    (solo URL remota + metadatos; se descargan bajo demanda).

Las escrituras son atómicas (tmp + os.replace) y están protegidas por un lock.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Iterable


class Library:
    def __init__(self, path: Path, library_dir: Path | None = None):
        self.path = Path(path)
        self.library_dir = Path(library_dir) if library_dir else self.path.parent / "picker"
        self._lock = threading.RLock()
        self.photos: dict[str, dict[str, Any]] = {}
        self.albums: dict[str, dict[str, Any]] = {}
        self.updated_at: float = 0.0
        self.revision: int = 0
        self.load()

    # ------------------------------------------------------------------ IO
    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                # Una biblioteca corrupta no debe impedir arrancar el servicio:
                # se guarda una copia y se empieza vacío.
                try:
                    self.path.replace(self.path.with_suffix(".json.corrupt"))
                except OSError:
                    pass
                return
            if not isinstance(raw, dict):
                return
            photos = raw.get("photos")
            albums = raw.get("albums")
            self.photos = photos if isinstance(photos, dict) else {}
            self.albums = albums if isinstance(albums, dict) else {}
            self.updated_at = float(raw.get("updated_at") or 0.0)
            self.revision = int(raw.get("revision") or 0)

    def save(self) -> None:
        with self._lock:
            self.updated_at = time.time()
            self.revision += 1
            payload = {
                "version": 1,
                "revision": self.revision,
                "updated_at": self.updated_at,
                "albums": self.albums,
                "photos": self.photos,
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, separators=(",", ":"))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    # ------------------------------------------------------------- consultas
    @property
    def lock(self) -> threading.RLock:
        return self._lock

    def get(self, photo_id: str) -> dict[str, Any] | None:
        with self._lock:
            photo = self.photos.get(photo_id)
            return copy.deepcopy(photo) if photo else None

    def count(self, provider: str | None = None) -> int:
        with self._lock:
            if provider is None:
                return len(self.photos)
            return sum(1 for p in self.photos.values() if p.get("provider") == provider)

    def count_album(self, album_id: str) -> int:
        with self._lock:
            return sum(1 for p in self.photos.values() if p.get("album_id") == album_id)

    def slideshow_photos(self) -> list[dict[str, Any]]:
        """Lista ordenada de fotos con los campos que necesita el marco."""
        with self._lock:
            return [
                {
                    "id": p["id"],
                    "path": f"/img/{p['id']}",
                    "width": p.get("width"),
                    "height": p.get("height"),
                    "date": p.get("date"),
                    "album": p.get("album") or "",
                    "provider": p.get("provider") or "",
                }
                for p in self.photos.values()
                if p.get("id")
            ]

    def album_meta(self, album_id: str) -> dict[str, Any] | None:
        with self._lock:
            meta = self.albums.get(album_id)
            return copy.deepcopy(meta) if meta else None

    # ------------------------------------------------------------ mutaciones
    def replace_album(
        self,
        album_id: str,
        album_meta: dict[str, Any],
        photos: Iterable[dict[str, Any]],
        *,
        complete: bool = True,
        provider: str = "shared",
    ) -> dict[str, int]:
        """Sustituye (o fusiona, si complete=False) las fotos de un álbum o fuente.

        ``provider`` identifica la fuente cuyas fotos obsoletas se eliminan
        (``shared`` para álbumes compartidos, ``google_web`` para el modo web).
        Devuelve {"added", "updated", "removed"}.
        """
        now = time.time()
        with self._lock:
            incoming: dict[str, dict[str, Any]] = {}
            for photo in photos:
                record = copy.deepcopy(photo)
                record["album_id"] = album_id
                old = self.photos.get(record["id"])
                record["added_at"] = (old or {}).get("added_at", now)
                incoming[record["id"]] = record

            removed = 0
            if complete:
                stale = [
                    pid
                    for pid, p in self.photos.items()
                    if p.get("provider") == provider
                    and p.get("album_id") == album_id
                    and pid not in incoming
                ]
                for pid in stale:
                    del self.photos[pid]
                removed = len(stale)

            added = updated = 0
            for pid, record in incoming.items():
                if pid in self.photos:
                    updated += 1
                else:
                    added += 1
                self.photos[pid] = record

            meta = dict(self.albums.get(album_id) or {})
            meta.update(album_meta)
            meta["photo_count"] = self.count_album(album_id)
            self.albums[album_id] = meta
            self.save()
            return {"added": added, "updated": updated, "removed": removed}

    def set_album_meta(self, album_id: str, **fields: Any) -> None:
        with self._lock:
            meta = dict(self.albums.get(album_id) or {})
            meta.update(fields)
            self.albums[album_id] = meta
            self.save()

    def remove_album(self, album_id: str) -> int:
        with self._lock:
            removed = [
                pid for pid, p in self.photos.items() if p.get("album_id") == album_id
            ]
            for pid in removed:
                del self.photos[pid]
            self.albums.pop(album_id, None)
            if removed or album_id:
                self.save()
            return len(removed)

    def upsert_picker_photos(self, new_photos: Iterable[dict[str, Any]]) -> dict[str, int]:
        """Inserta o actualiza fotos importadas vía Picker (se acumulan)."""
        now = time.time()
        added = updated = 0
        with self._lock:
            for photo in new_photos:
                record = copy.deepcopy(photo)
                pid = record["id"]
                old = self.photos.get(pid)
                if old is not None:
                    record["added_at"] = old.get("added_at", now)
                    updated += 1
                else:
                    record["added_at"] = now
                    added += 1
                self.photos[pid] = record
            if added or updated:
                self.save()
        return {"added": added, "updated": updated}

    def clear_picker_photos(self) -> list[str]:
        """Elimina las fotos del proveedor Picker. Devuelve sus ficheros locales."""
        with self._lock:
            removed = [pid for pid, p in self.photos.items() if p.get("provider") == "picker"]
            files: list[str] = []
            for pid in removed:
                local = self.photos[pid].get("local_file")
                if local:
                    files.append(local)
                del self.photos[pid]
            if removed:
                self.save()
            return files
