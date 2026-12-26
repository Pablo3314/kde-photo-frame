"""Configuración persistente del servicio (config.json)."""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

CLOCK_CORNERS = ("topRight", "topLeft", "bottomRight", "bottomLeft")
TRANSITIONS = ("kenburns", "fade", "none")
FIT_MODES = ("auto", "cover", "contain")


class ConfigError(ValueError):
    """La configuración recibida no es válida."""


DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "albums": [],
    "picker": {"client_id": "", "client_secret": ""},
    "sync": {"interval_minutes": 360},
    "cache": {"max_mb": 1024},
    "updates": {"auto_check": True, "auto_update": False},
    "weather": {"enabled": False, "latitude": None, "longitude": None, "place": ""},
    "appearance": {
        "slide_interval": 20,
        "transition": "kenburns",
        "fit_mode": "auto",
        "show_clock": True,
        "show_date": True,
        "show_weather": True,
        "show_photo_info": True,
        "use_24h": True,
        "clock_corner": "topRight",
        "shuffle": True,
        "dim": 0.35,
    },
    "server": {"host": "127.0.0.1", "port": 8765},
}


def _merge(base: Any, override: Any) -> Any:
    if isinstance(base, dict) and isinstance(override, dict):
        result = copy.deepcopy(base)
        for key, value in override.items():
            # Las claves desconocidas se ignoran: solo se conserva lo que existe
            # en la configuración por defecto.
            if key in result:
                result[key] = _merge(result[key], value)
        return result
    return copy.deepcopy(override)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _require_bool(value: Any, name: str) -> None:
    if not isinstance(value, bool):
        raise ConfigError(f"'{name}' debe ser verdadero o falso")


def _require_number(value: Any, name: str, minimum: float, maximum: float) -> None:
    if not _is_number(value) or not (minimum <= float(value) <= maximum):
        raise ConfigError(f"'{name}' debe estar entre {minimum} y {maximum}")


def validate_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Valida y normaliza la configuración. Lanza ConfigError si algo falla."""
    if not isinstance(cfg, dict):
        raise ConfigError("La configuración debe ser un objeto JSON")

    # --- apariencia -------------------------------------------------------
    app = cfg["appearance"]
    interval = app["slide_interval"]
    if isinstance(interval, bool) or not isinstance(interval, (int, float)) or not (5 <= interval <= 3600):
        raise ConfigError("'slide_interval' debe estar entre 5 y 3600 segundos")
    app["slide_interval"] = int(interval)
    if app["transition"] not in TRANSITIONS:
        raise ConfigError("'transition' debe ser kenburns, fade o none")
    if app["fit_mode"] not in FIT_MODES:
        raise ConfigError("'fit_mode' debe ser auto, cover o contain")
    if app["clock_corner"] not in CLOCK_CORNERS:
        raise ConfigError("'clock_corner' no es válido")
    for name in ("show_clock", "show_date", "show_weather", "show_photo_info", "use_24h", "shuffle"):
        _require_bool(app[name], name)
    _require_number(app["dim"], "dim", 0.0, 0.85)

    # --- servicios --------------------------------------------------------
    _require_number(cfg["sync"]["interval_minutes"], "interval_minutes", 5, 10080)
    cfg["sync"]["interval_minutes"] = int(cfg["sync"]["interval_minutes"])
    _require_number(cfg["cache"]["max_mb"], "max_mb", 64, 102400)
    cfg["cache"]["max_mb"] = int(cfg["cache"]["max_mb"])

    # --- actualizaciones --------------------------------------------------
    updates = cfg["updates"]
    _require_bool(updates["auto_check"], "updates.auto_check")
    _require_bool(updates["auto_update"], "updates.auto_update")

    # --- clima ------------------------------------------------------------
    weather = cfg["weather"]
    _require_bool(weather["enabled"], "weather.enabled")
    if weather["latitude"] is not None:
        _require_number(weather["latitude"], "weather.latitude", -90, 90)
    if weather["longitude"] is not None:
        _require_number(weather["longitude"], "weather.longitude", -180, 180)
    if not isinstance(weather["place"], str) or len(weather["place"]) > 120:
        raise ConfigError("'weather.place' no es válido")

    # --- credenciales Picker ---------------------------------------------
    picker = cfg["picker"]
    for name in ("client_id", "client_secret"):
        value = picker[name]
        if not isinstance(value, str) or len(value) > 500:
            raise ConfigError(f"'picker.{name}' no es válido")
        picker[name] = value.strip()

    # --- servidor ---------------------------------------------------------
    server = cfg["server"]
    if server["host"] not in ("127.0.0.1", "localhost"):
        raise ConfigError("El servicio solo puede escuchar en 127.0.0.1")
    port = server["port"]
    if isinstance(port, bool) or not isinstance(port, int) or not (1024 <= port <= 65535):
        raise ConfigError("'server.port' debe estar entre 1024 y 65535")

    # --- álbumes ----------------------------------------------------------
    albums = cfg["albums"]
    if not isinstance(albums, list):
        raise ConfigError("'albums' debe ser una lista")
    for album in albums:
        if not isinstance(album, dict) or not isinstance(album.get("url"), str):
            raise ConfigError("Álbum inválido en la configuración")

    return cfg


def normalize_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Mezcla cfg sobre los valores por defecto manteniendo solo claves conocidas."""
    return validate_config(_merge(DEFAULT_CONFIG, cfg))


class ConfigManager:
    """Lectura/escritura segura de config.json."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self.load()

    def load(self) -> dict[str, Any]:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    self._data = normalize_config(raw if isinstance(raw, dict) else {})
                except (OSError, ValueError) as exc:
                    raise ConfigError(f"No se pudo leer {self.path}: {exc}") from exc
            else:
                self._data = copy.deepcopy(DEFAULT_CONFIG)
            return copy.deepcopy(self._data)

    @property
    def data(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, ensure_ascii=False, indent=2)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def replace(self, data: dict[str, Any]) -> dict[str, Any]:
        """Valida, guarda y devuelve la nueva configuración."""
        with self._lock:
            new_data = normalize_config(data)
            self._data = new_data
            try:
                self.save()
            except OSError:
                # revertimos en memoria si no se pudo escribir
                self.load()
                raise
            return copy.deepcopy(self._data)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Aplica un parche parcial (solo claves conocidas) y guarda."""
        with self._lock:
            merged = _merge(self._data, patch or {})
            # No permitimos que un parche reemplace la lista de álbumes ni el servidor.
            merged["albums"] = copy.deepcopy(self._data["albums"])
            merged["server"] = copy.deepcopy(self._data["server"])
            return self.replace(merged)

    def mutate(self, fn) -> dict[str, Any]:
        """Aplica fn(cfg) sobre una copia, valida y guarda."""
        with self._lock:
            candidate = copy.deepcopy(self._data)
            fn(candidate)
            return self.replace(candidate)
