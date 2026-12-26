"""Servidor HTTP local del Marco de Fotos (API + imágenes + asistente web)."""

from __future__ import annotations

import html
import json
import logging
import mimetypes
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .config import ConfigError
from .imagecache import ImageError
from .service import PhotoFrameService, ServiceError

LOGGER = logging.getLogger("photoframe.server")

MAX_BODY_BYTES = 1024 * 1024
STATIC_FILES = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "favicon.svg": "image/svg+xml",
}
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}


def _oauth_page(ok: bool, message: str) -> str:
    color = "#34a853" if ok else "#ea4335"
    safe = html.escape(message)
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Marco de Fotos · Google Fotos</title>
<style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1020;color:#eef2ff;
font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}}
.card{{max-width:520px;margin:24px;padding:36px;border-radius:20px;background:#151b30;
border:1px solid #2a3354;box-shadow:0 20px 60px rgba(0,0,0,.45);text-align:center}}
.dot{{width:56px;height:56px;border-radius:50%;background:{color};display:grid;place-items:center;
margin:0 auto 20px;font-size:28px;color:#fff}}
h1{{font-size:22px;margin:0 0 12px}} p{{color:#b8c2e0;line-height:1.55;margin:0 0 24px}}
a{{color:#8ab4f8}}
</style></head><body><div class="card">
<div class="dot">{'✓' if ok else '!'}</div>
<h1>{'Autorización completada' if ok else 'No se pudo autorizar'}</h1>
<p>{safe}</p>
<a href="/">Volver al asistente de Marco de Fotos</a>
</div></body></html>"""


class PhotoFrameHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address: tuple[str, int], service: PhotoFrameService):
        self.service = service
        super().__init__(server_address, PhotoFrameHandler)


class PhotoFrameHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PhotoFrame/1.0"
    server: PhotoFrameHTTPServer  # type: ignore[assignment]

    # ---------------------------------------------------------------- utils
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        LOGGER.debug("%s - %s", self.address_string(), fmt % args)

    @property
    def service(self) -> PhotoFrameService:
        return self.server.service

    def _host_allowed(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        if not host:
            return True
        if host.startswith("["):
            hostname = host.split("]")[0] + "]"
        else:
            hostname = host.split(":")[0]
        return hostname in _LOCAL_HOSTS

    def _send(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

    def _error(self, status: int, message: str) -> None:
        self._json(status, {"ok": False, "error": message})

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ServiceError("Content-Length inválido", 400)
        if length < 0 or length > MAX_BODY_BYTES:
            raise ServiceError("Cuerpo de la petición demasiado grande", 413)
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ServiceError("JSON inválido", 400)
        if not isinstance(data, dict):
            raise ServiceError("Se esperaba un objeto JSON", 400)
        return data

    # -------------------------------------------------------------- dispatch
    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch("DELETE")

    def _dispatch(self, method: str) -> None:
        if not self._host_allowed():
            self._error(403, "Host no permitido")
            return
        parsed = urlsplit(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)
        try:
            if path.startswith("/static/"):
                if method != "GET":
                    raise ServiceError("Método no permitido", 405)
                self._serve_static(path[len("/static/"):])
            elif path in ("/", "/index.html"):
                if method != "GET":
                    raise ServiceError("Método no permitido", 405)
                self._serve_static("index.html")
            elif path == "/favicon.ico":
                self._serve_static("favicon.svg")
            elif path == "/healthz":
                self._json(200, {"ok": True})
            elif path == "/oauth/callback":
                self._oauth_callback(query)
            elif path == "/api/state":
                self._require(method, "GET")
                self._json(200, self.service.state())
            elif path == "/api/slideshow":
                self._require(method, "GET")
                self._json(200, self.service.slideshow())
            elif path == "/api/config":
                if method == "GET":
                    self._json(200, self.service.public_config())
                elif method in ("PATCH", "POST"):
                    body = self._read_json()
                    self._json(200, self.service.update_config(body))
                else:
                    raise ServiceError("Método no permitido", 405)
            elif path == "/api/sync":
                self._require(method, "POST")
                if self.service.start_sync():
                    self._json(202, {"ok": True, "started": True, "sync": self.service.state()["sync"]})
                else:
                    self._error(409, "Ya hay una sincronización en curso.")
            elif path == "/api/albums":
                self._require(method, "POST")
                body = self._read_json()
                url = body.get("url")
                if not isinstance(url, str):
                    raise ServiceError("Falta el enlace del álbum", 400)
                album = self.service.add_album(url, start_sync=True)
                self._json(201, {"ok": True, "album": album})
            elif re.fullmatch(r"/api/albums/[^/]+/sync", path):
                self._require(method, "POST")
                album_id = path.split("/")[3]
                if self.service.sync_album_async(album_id):
                    self._json(202, {"ok": True, "started": True})
                else:
                    self._error(409, "Ya hay una sincronización en curso.")
            elif re.fullmatch(r"/api/albums/[^/]+", path):
                self._require(method, "DELETE")
                album_id = path.split("/")[3]
                self._json(200, {"ok": True, **self.service.remove_album(album_id)})
            elif path == "/api/weather":
                self._require(method, "GET")
                force = (query.get("force") or ["0"])[0] in ("1", "true", "yes")
                self._json(200, self.service.get_weather(force=force))
            elif path == "/api/weather/locate":
                self._require(method, "POST")
                self._json(200, {"ok": True, **self.service.locate_weather()})
            elif path == "/api/picker/status":
                self._require(method, "GET")
                self._json(200, self.service.picker_overview())
            elif path == "/api/picker/start":
                self._require(method, "POST")
                job = self.service.start_picker_job()
                self._json(202, {"ok": True, "job": job})
            elif path == "/api/picker/cancel":
                self._require(method, "POST")
                self._json(200, {"ok": True, "job": self.service.cancel_picker_job()})
            elif path == "/api/picker/disconnect":
                self._require(method, "POST")
                self._json(200, {"ok": True, "picker": self.service.disconnect_picker()})
            elif path == "/api/picker/clear":
                self._require(method, "POST")
                result = self.service.clear_picker_photos()
                self._json(200, {"ok": True, **result, "picker": self.service.state()["picker"]})
            elif path == "/api/frame/open":
                self._require(method, "POST")
                body = self._read_json()
                fullscreen = bool(body.get("fullscreen", True))
                self._json(200, {"ok": True, **self.service.open_frame(fullscreen=fullscreen)})
            elif path == "/api/web/status":
                self._require(method, "GET")
                self._json(200, {"ok": True, **self.service.web_overview()})
            elif path == "/api/web/login":
                self._require(method, "POST")
                self._json(200, {"ok": True, **self.service.open_web_login()})
            elif path == "/api/web/session":
                self._require(method, "POST")
                body = self._read_json()
                if "cookies" not in body:
                    raise ServiceError("Falta la lista de cookies de la sesión", 400)
                user_agent = body.get("user_agent")
                if user_agent is not None and not isinstance(user_agent, str):
                    raise ServiceError("'user_agent' no es válido", 400)
                overview = self.service.save_web_session(body.get("cookies"), user_agent)
                self._json(200, {"ok": True, **overview})
            elif path == "/api/web/sync":
                self._require(method, "POST")
                overview = self.service.start_web_sync()
                self._json(202, {"ok": True, "started": True, **overview})
            elif path == "/api/web/disconnect":
                self._require(method, "POST")
                self._json(200, {"ok": True, **self.service.disconnect_web()})
            elif path == "/api/updates/status":
                self._require(method, "GET")
                self._json(200, self.service.updates_status())
            elif path == "/api/updates/check":
                self._require(method, "POST")
                self._json(200, self.service.check_updates())
            elif path == "/api/updates/apply":
                self._require(method, "POST")
                self._json(202, self.service.apply_update())
            elif path.startswith("/img/"):
                self._require(method, "GET")
                self._serve_image(path[len("/img/"):], query)
            else:
                self._error(404, "No encontrado")
        except ServiceError as exc:
            self._error(exc.status, exc.message)
        except ConfigError as exc:
            self._error(400, str(exc))
        except ImageError as exc:
            self._error(502, str(exc))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # noqa: BLE001
            LOGGER.exception("Error no controlado atendiendo %s %s", method, path)
            try:
                self._error(500, "Error interno del servicio")
            except Exception:
                pass

    def _require(self, method: str, expected: str) -> None:
        if method != expected:
            raise ServiceError("Método no permitido", 405)

    # ------------------------------------------------------------- recursos
    def _serve_static(self, name: str) -> None:
        if name not in STATIC_FILES:
            raise ServiceError("No encontrado", 404)
        base: Path = self.service.paths.web_dir
        try:
            body = (base / name).read_bytes()
        except OSError:
            raise ServiceError("Recurso no disponible", 404)
        cache = "no-cache" if name in ("index.html", "app.js", "style.css") else "public, max-age=86400"
        self._send(200, body, STATIC_FILES[name], {"Cache-Control": cache})

    def _serve_image(self, photo_id: str, query: dict[str, list[str]]) -> None:
        photo = self.service.library.get(photo_id)
        if photo is None:
            raise ServiceError("Foto no encontrada", 404)
        raw_w = (query.get("w") or ["1920"])[0]
        try:
            width = int(raw_w)
        except ValueError:
            raise ServiceError("Parámetro w inválido", 400)
        if width < 160 or width > 4096:
            raise ServiceError("Parámetro w fuera de rango (160-4096)", 400)
        aspect: float | None = None
        raw_ar = (query.get("ar") or [None])[0]
        if raw_ar is not None and raw_ar != "":
            try:
                val = float(raw_ar)
                if 0.3 <= val <= 3.5:
                    aspect = round(val, 1)
            except ValueError:
                aspect = None
        path, media_type = self.service.image_cache.get(photo, width, aspect=aspect)
        try:
            body = path.read_bytes()
        except OSError as exc:
            raise ImageError("No se pudo leer la imagen de la caché") from exc
        self._send(
            200,
            body,
            media_type,
            {"Cache-Control": "public, max-age=86400, immutable"},
        )
        _ = mimetypes  # (import conservado por si se amplían tipos)

    def _oauth_callback(self, query: dict[str, list[str]]) -> None:
        params = {key: values[0] for key, values in query.items() if values}
        ok, message = self.service.handle_oauth_callback(params)
        body = _oauth_page(ok, message).encode("utf-8")
        self._send(200, body, "text/html; charset=utf-8", {"Cache-Control": "no-store"})


def make_server(service: PhotoFrameService, host: str | None = None, port: int | None = None) -> PhotoFrameHTTPServer:
    """Crea (sin arrancar) el servidor HTTP. Con port=0 usa un puerto libre."""
    if host is None:
        host = service.config.data["server"]["host"]
    if port is None:
        port = int(service.config.data["server"]["port"])
    return PhotoFrameHTTPServer((host, port), service)


def serve_forever(service: PhotoFrameService) -> None:
    httpd = make_server(service)
    host, port = httpd.server_address[:2]
    LOGGER.info("Marco de Fotos escuchando en http://%s:%s", host, port)
    print(f"Marco de Fotos: asistente en http://{host}:{port}/", flush=True)
    service.start_scheduler()
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        service.stop_scheduler()
        httpd.server_close()


def start_in_thread(service: PhotoFrameService) -> tuple[PhotoFrameHTTPServer, threading.Thread, str]:
    """Arranca el servidor en un hilo (útil para tests y para el modo desarrollo)."""
    httpd = make_server(service, port=0 if service.port == 0 else None)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    thread.start()
    host, port = httpd.server_address[:2]
    return httpd, thread, f"http://{host}:{port}"
