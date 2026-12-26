"""Clima actual opcional (Open-Meteo, sin clave de API) y geolocalización por IP."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

import requests

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
CACHE_SECONDS = 15 * 60

# Códigos WMO → (descripción en español, icono lógico)
_WMO: dict[int, tuple[str, str]] = {
    0: ("Despejado", "sun"),
    1: ("Mayormente despejado", "sun"),
    2: ("Parcialmente nublado", "partly"),
    3: ("Nublado", "cloud"),
    45: ("Niebla", "fog"),
    48: ("Niebla helada", "fog"),
    51: ("Llovizna ligera", "rain"),
    53: ("Llovizna", "rain"),
    55: ("Llovizna intensa", "rain"),
    56: ("Llovizna helada", "rain"),
    57: ("Llovizna helada intensa", "rain"),
    61: ("Lluvia ligera", "rain"),
    63: ("Lluvia", "rain"),
    65: ("Lluvia intensa", "rain"),
    66: ("Lluvia helada", "rain"),
    67: ("Lluvia helada intensa", "rain"),
    71: ("Nieve ligera", "snow"),
    73: ("Nieve", "snow"),
    75: ("Nieve intensa", "snow"),
    77: ("Granos de nieve", "snow"),
    80: ("Chubascos ligeros", "showers"),
    81: ("Chubascos", "showers"),
    82: ("Chubascos intensos", "showers"),
    85: ("Chubascos de nieve", "snow"),
    86: ("Chubascos de nieve intensos", "snow"),
    95: ("Tormenta", "thunder"),
    96: ("Tormenta con granizo", "thunder"),
    99: ("Tormenta fuerte con granizo", "thunder"),
}


def describe_wmo(code: Any) -> tuple[str, str]:
    try:
        return _WMO.get(int(code), ("Tiempo variable", "cloud"))
    except (TypeError, ValueError):
        return ("Tiempo variable", "cloud")


class WeatherService:
    def __init__(
        self,
        config_manager,
        session: requests.Session | None = None,
        clock: Callable[[], float] = time.time,
        timeout: float = 8.0,
    ):
        self._config = config_manager
        self._session = session or requests.Session()
        self._clock = clock
        self._timeout = timeout
        self._lock = threading.Lock()
        self._cache: dict[str, Any] | None = None
        self._cache_key: tuple[Any, Any] | None = None
        self._cache_time = 0.0

    def get(self, force: bool = False) -> dict[str, Any]:
        cfg = self._config.data["weather"]
        if not cfg.get("enabled"):
            return {"enabled": False}
        lat, lon = cfg.get("latitude"), cfg.get("longitude")
        if lat is None or lon is None:
            return {"enabled": True, "available": False, "error": "Falta configurar la ubicación"}
        key = (round(float(lat), 4), round(float(lon), 4))
        with self._lock:
            now = self._clock()
            if (
                not force
                and self._cache is not None
                and self._cache_key == key
                and now - self._cache_time < CACHE_SECONDS
            ):
                return dict(self._cache)
            try:
                result = self._fetch(key[0], key[1])
            except Exception as exc:  # red, JSON, etc.
                if self._cache is not None and self._cache_key == key:
                    stale = dict(self._cache)
                    stale["stale"] = True
                    return stale
                return {
                    "enabled": True,
                    "available": False,
                    "error": f"No se pudo obtener el clima: {exc}",
                    "place": cfg.get("place") or "",
                }
            result["place"] = cfg.get("place") or ""
            self._cache = dict(result)
            self._cache_key = key
            self._cache_time = now
            return dict(result)

    def _fetch(self, lat: float, lon: float) -> dict[str, Any]:
        response = self._session.get(
            OPEN_METEO_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,apparent_temperature,is_day,weather_code",
                "timezone": "auto",
                "forecast_days": 1,
            },
            headers={"User-Agent": "photoframe/1.0"},
            timeout=self._timeout,
        )
        response.raise_for_status()
        payload = response.json()
        current = payload.get("current") if isinstance(payload, dict) else None
        if not isinstance(current, dict) or current.get("temperature_2m") is None:
            raise ValueError("respuesta sin datos actuales")
        code = current.get("weather_code", current.get("weathercode"))
        description, icon = describe_wmo(code)
        temperature = float(current["temperature_2m"])
        apparent = current.get("apparent_temperature")
        return {
            "enabled": True,
            "available": True,
            "temperature": round(temperature, 1),
            "apparent": round(float(apparent), 1) if apparent is not None else None,
            "code": int(code) if code is not None else None,
            "description": description,
            "icon": icon,
            "is_day": bool(current.get("is_day", 1)),
            "updated": self._clock(),
        }


def locate_by_ip(session: requests.Session | None = None, timeout: float = 8.0) -> dict[str, Any]:
    """Estima la ubicación aproximada a partir de la IP pública (dos servicios)."""
    session = session or requests.Session()
    errors: list[str] = []
    try:
        response = session.get("https://ipwho.is/", headers={"User-Agent": "photoframe/1.0"}, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict) and data.get("success") and data.get("latitude") is not None:
            place = ", ".join(
                part for part in (data.get("city"), data.get("region"), data.get("country")) if part
            )
            return {
                "latitude": float(data["latitude"]),
                "longitude": float(data["longitude"]),
                "place": place or "Mi ubicación",
            }
        errors.append("ipwho.is sin resultado")
    except Exception as exc:
        errors.append(str(exc))
    try:
        response = session.get("https://ipapi.co/json/", headers={"User-Agent": "photoframe/1.0"}, timeout=timeout)
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict) and data.get("latitude") is not None and data.get("longitude") is not None:
            place = ", ".join(
                part
                for part in (data.get("city"), data.get("region"), data.get("country_name"))
                if part
            )
            return {
                "latitude": float(data["latitude"]),
                "longitude": float(data["longitude"]),
                "place": place or "Mi ubicación",
            }
        errors.append("ipapi.co sin resultado")
    except Exception as exc:
        errors.append(str(exc))
    raise RuntimeError("No se pudo detectar la ubicación (" + "; ".join(errors) + ")")
