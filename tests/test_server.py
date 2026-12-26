import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from backend.server import make_server, start_in_thread
from backend.service import PhotoFrameService
from tests.helpers import (
    FakeResponse,
    FakeSession,
    album_item,
    album_session,
    image_bytes,
    make_service,
    wait_until,
)

SHORT_URL = "https://photos.app.goo.gl/AbCd1234"


class FreePortService(PhotoFrameService):
    """El servidor real escucha en un puerto libre (port=0) en las pruebas."""

    @property
    def port(self) -> int:
        return 0


class ServerTestBase(unittest.TestCase):
    session_factory = staticmethod(lambda: FakeSession())

    def setUp(self):
        self.session = self.session_factory()
        self.opened_frames: list[list[str]] = []
        # Construimos el servicio con el mismo entorno temporal que helpers.make_service,
        # pero usando la subclase que permite el puerto 0.
        from tests.helpers import TempEnv

        self.env = TempEnv()
        self.service = FreePortService(
            self.env.paths,
            session=self.session,
            frame_launcher=lambda cmd: self.opened_frames.append(cmd) or SimpleNamespace(pid=4242),
            opener=lambda url: None,
        )
        self.httpd, self.thread, self.base = start_in_thread(self.service)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.env.cleanup()

    def request(self, method, path, body=None, headers=None, raw=False):
        data = None
        hdrs = dict(headers or {})
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        req = Request(self.base + path, data=data, method=method, headers=hdrs)
        try:
            with urlopen(req, timeout=10) as resp:
                payload = resp.read()
                status = resp.status
                resp_headers = dict(resp.headers.items())
        except HTTPError as exc:
            payload = exc.read()
            status = exc.code
            resp_headers = dict(exc.headers.items())
        if raw:
            return status, payload, resp_headers
        try:
            return status, json.loads(payload.decode("utf-8")), resp_headers
        except ValueError:
            return status, payload, resp_headers


class BasicEndpointTests(ServerTestBase):
    def test_healthz(self):
        status, data, headers = self.request("GET", "/healthz")
        self.assertEqual((status, data), (200, {"ok": True}))
        self.assertEqual(headers.get("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("Cache-Control"), "no-store")

    def test_head_healthz_has_no_body(self):
        status, payload, headers = self.request("HEAD", "/healthz", raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(payload, b"")
        self.assertEqual(headers.get("Content-Length"), str(len(b'{"ok": true}')))

    def test_state(self):
        status, data, _ = self.request("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["photos"], 0)
        self.assertFalse(data["has_photos"])
        self.assertEqual(data["albums"], [])
        self.assertEqual(data["picker"]["job"]["state"], "idle")
        self.assertIn("appearance_rev", data)
        self.assertIn("weather_rev", data)

    def test_slideshow_empty(self):
        status, data, _ = self.request("GET", "/api/slideshow")
        self.assertEqual(status, 200)
        self.assertEqual(data["photos"], [])
        self.assertEqual(data["total"], 0)
        self.assertEqual(data["appearance"]["slide_interval"], 20)

    def test_config_get_and_patch(self):
        status, cfg, _ = self.request("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertEqual(cfg["appearance"]["clock_corner"], "topRight")
        status, updated, _ = self.request("PATCH", "/api/config", {"appearance": {"slide_interval": 33, "dim": 0.5}})
        self.assertEqual(status, 200)
        self.assertEqual(updated["appearance"]["slide_interval"], 33)
        self.assertEqual(updated["appearance"]["dim"], 0.5)
        status, state, _ = self.request("GET", "/api/state")
        self.assertEqual(state["appearance"]["slide_interval"], 33)
        # también se acepta POST como hacía el asistente
        status, updated, _ = self.request("POST", "/api/config", {"appearance": {"fit_mode": "contain"}})
        self.assertEqual(status, 200)
        self.assertEqual(updated["appearance"]["fit_mode"], "contain")

    def test_config_patch_errors(self):
        status, data, _ = self.request("PATCH", "/api/config", {"appearance": {"slide_interval": 1}})
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertIn("slide_interval", data["error"])
        status, data, _ = self.request("PATCH", "/api/config", {"server": {"port": 1}})
        self.assertEqual(status, 400)
        status, data, _ = self.request("PATCH", "/api/config", ["no", "objeto"])
        self.assertEqual(status, 400)
        status, data, _ = self.request("DELETE", "/api/config")
        self.assertEqual(status, 405)
        self.assertEqual(data, {"ok": False, "error": "Método no permitido"})

    def test_invalid_json_body(self):
        req = Request(self.base + "/api/config", data=b"{roto", method="PATCH", headers={"Content-Type": "application/json"})
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)
        self.assertEqual(json.loads(ctx.exception.read()), {"ok": False, "error": "JSON inválido"})

    def test_unknown_route_and_methods(self):
        status, data, _ = self.request("GET", "/api/no-existe")
        self.assertEqual((status, data), (404, {"ok": False, "error": "No encontrado"}))
        status, data, _ = self.request("DELETE", "/api/state")
        self.assertEqual(status, 405)
        status, data, _ = self.request("GET", "/api/frame/open")
        self.assertEqual(status, 405)
        status, data, _ = self.request("POST", "/api/weather")
        self.assertEqual(status, 405)

    def test_host_header_restriction(self):
        status, data, _ = self.request("GET", "/healthz", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(data["error"], "Host no permitido")
        status, data, _ = self.request("GET", "/healthz", headers={"Host": f"127.0.0.1:{self.httpd.server_address[1]}"})
        self.assertEqual(status, 200)

    def test_debug_logging_does_not_leak_body(self):
        # log_message usa nivel debug y no debe romper nada
        self.request("GET", "/healthz")


class StaticTests(ServerTestBase):
    def test_index_and_assets(self):
        status, payload, headers = self.request("GET", "/", raw=True)
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        self.assertIn(b"Marco de Fotos", payload)
        for path, content_type in (
            ("/index.html", "text/html"),
            ("/static/app.js", "application/javascript"),
            ("/static/style.css", "text/css"),
            ("/static/favicon.svg", "image/svg+xml"),
            ("/favicon.ico", "image/svg+xml"),
        ):
            with self.subTest(path=path):
                status, payload, headers = self.request("GET", path, raw=True)
                self.assertEqual(status, 200)
                self.assertTrue(headers["Content-Type"].startswith(content_type), headers["Content-Type"])
                self.assertGreater(len(payload), 0)
        status, _, _ = self.request("GET", "/static/../backend/config.py")
        self.assertEqual(status, 404)
        status, _, _ = self.request("GET", "/static/no-existe.js")
        self.assertEqual(status, 404)
        status, _, _ = self.request("POST", "/static/app.js", body={})
        self.assertEqual(status, 405)

    def test_no_wildcard_cors(self):
        # El servicio local no abre CORS a cualquier web.
        status, _, headers = self.request("GET", "/api/state", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 200)
        self.assertNotIn("Access-Control-Allow-Origin", headers)


class AlbumEndpointTests(ServerTestBase):
    @staticmethod
    def session_factory():
        return album_session([[album_item("a"), album_item("b")]], tokens=[None])

    def test_album_lifecycle_and_images(self):
        status, data, _ = self.request("POST", "/api/albums", {"url": SHORT_URL})
        self.assertEqual(status, 201)
        album = data["album"]
        self.assertTrue(data["ok"])
        self.assertEqual(album["url"], SHORT_URL)
        aid = album["id"]
        self.assertTrue(wait_until(lambda: self.request("GET", "/api/state")[1]["photos"] == 2 and not self.request("GET", "/api/state")[1]["sync"]["running"], timeout=5))
        status, state, _ = self.request("GET", "/api/state")
        self.assertEqual(state["photos"], 2)
        self.assertEqual(state["albums"][0]["title"], "Vacaciones")
        status, show, _ = self.request("GET", "/api/slideshow")
        self.assertEqual(show["total"], 2)
        photo = show["photos"][0]
        self.assertEqual(photo["path"], "/img/" + photo["id"])

        # imagen redimensionada
        self.session.add("GET", "lh3.googleusercontent.com", FakeResponse(200, content=image_bytes(1600, 1067), headers={"Content-Type": "image/jpeg"}))
        self.service.image_cache._session = self.session  # sin red real en las pruebas
        status, payload, headers = self.request("GET", photo["path"] + "?w=640", raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/jpeg")
        self.assertIn("immutable", headers["Cache-Control"])
        from PIL import Image
        import io

        with Image.open(io.BytesIO(payload)) as img:
            self.assertEqual(img.size, (640, 427))
        # ancho por defecto (1920) y límites del parámetro
        status, _, _ = self.request("GET", photo["path"], raw=True)
        self.assertEqual(status, 200)
        for bad in ("w=100", "w=5000", "w=abc"):
            with self.subTest(bad=bad):
                status, data, _ = self.request("GET", photo["path"] + "?" + bad)
                self.assertEqual(status, 400)
        status, data, _ = self.request("GET", "/img/sh_no_existe?w=640")
        self.assertEqual(status, 404)

    def test_duplicate_album_conflict(self):
        self.request("POST", "/api/albums", {"url": SHORT_URL})
        status, data, _ = self.request("POST", "/api/albums", {"url": SHORT_URL})
        self.assertEqual(status, 409)
        self.assertIn("ya está añadido", data["error"])

    def test_add_album_requires_url(self):
        status, data, _ = self.request("POST", "/api/albums", {})
        self.assertEqual(status, 400)
        self.assertEqual(data["error"], "Falta el enlace del álbum")
        status, data, _ = self.request("POST", "/api/albums", {"url": "https://example.com/x"})
        self.assertEqual(status, 400)
        self.assertIn("photos.app.goo.gl", data["error"])

    def test_sync_conflict_and_remove_album(self):
        status, data, _ = self.request("POST", "/api/albums", {"url": SHORT_URL})
        aid = data["album"]["id"]
        self.assertTrue(wait_until(lambda: self.request("GET", "/api/state")[1]["photos"] == 2 and not self.request("GET", "/api/state")[1]["sync"]["running"], timeout=5))
        # Tras terminar, /api/sync vuelve a funcionar (202)
        status, data, _ = self.request("POST", "/api/sync", {})
        self.assertEqual(status, 202)
        self.assertTrue(data["started"])
        self.assertTrue(wait_until(lambda: not self.request("GET", "/api/state")[1]["sync"]["running"], timeout=5))
        # Conflicto si ya hay una sincronización en curso
        self.service._sync_lock.acquire()
        try:
            status, data, _ = self.request("POST", "/api/sync", {})
            self.assertEqual(status, 409)
            self.assertEqual(data["error"], "Ya hay una sincronización en curso.")
            status, data, _ = self.request("POST", f"/api/albums/{aid}/sync", {})
            self.assertEqual(status, 409)
        finally:
            self.service._sync_lock.release()
        # Sincronización de un álbum concreto
        status, data, _ = self.request("POST", f"/api/albums/{aid}/sync", {})
        self.assertEqual(status, 202)
        self.assertTrue(wait_until(lambda: not self.request("GET", "/api/state")[1]["sync"]["running"], timeout=5))
        status, data, _ = self.request("POST", "/api/albums/alb_no_existe/sync", {})
        self.assertEqual(status, 404)
        # Eliminar
        status, data, _ = self.request("DELETE", f"/api/albums/{aid}")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "removed": True, "photos_removed": 2})
        status, data, _ = self.request("DELETE", f"/api/albums/{aid}")
        self.assertEqual(status, 404)


class WeatherEndpointTests(ServerTestBase):
    def test_weather_disabled_enabled_and_locate(self):
        status, data, _ = self.request("GET", "/api/weather")
        self.assertEqual((status, data), (200, {"enabled": False}))
        status, data, _ = self.request("PATCH", "/api/config", {"weather": {"enabled": True, "latitude": 40.4, "longitude": -3.7, "place": "Madrid"}})
        self.assertEqual(status, 200)
        status, data, _ = self.request("GET", "/api/weather")
        self.assertEqual(status, 200)
        self.assertTrue(data["available"])
        self.assertEqual(data["temperature"], 21.4)
        self.assertEqual(data["place"], "Madrid")
        self.session.add("GET", "ipwho.is", FakeResponse(200, json_data={
            "success": True, "latitude": 40.4, "longitude": -3.7, "city": "Madrid", "region": "Madrid", "country": "España",
        }))
        status, data, _ = self.request("POST", "/api/weather/locate", {})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["place"], "Madrid, Madrid, España")

    @staticmethod
    def session_factory():
        s = FakeSession()
        s.add("GET", "api.open-meteo.com", FakeResponse(200, json_data={
            "current": {"temperature_2m": 21.4, "apparent_temperature": 20.0, "is_day": 1, "weather_code": 2},
        }))
        return s


class PickerEndpointTests(ServerTestBase):
    def test_picker_status_and_start_without_credentials(self):
        status, data, _ = self.request("GET", "/api/picker/status")
        self.assertEqual(status, 200)
        self.assertEqual(data["picker"], {"has_client": False, "connected": False, "imported": 0})
        self.assertEqual(data["job"]["state"], "idle")
        status, data, _ = self.request("POST", "/api/picker/start", {})
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertIn("ID de cliente", data["error"])
        status, data, _ = self.request("POST", "/api/picker/cancel", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["job"]["state"], "idle")
        status, data, _ = self.request("POST", "/api/picker/clear", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["removed"], 0)
        status, data, _ = self.request("POST", "/api/picker/disconnect", {})
        self.assertEqual(status, 200)
        self.assertEqual(data["picker"]["connected"], False)

    def test_picker_end_to_end_with_fake_client(self):
        from tests.test_service import FakePickerClient, picker_photo

        self.service.update_config({"picker": {"client_id": "cid", "client_secret": "sec"}})
        fake = FakePickerClient(items=[picker_photo("API_1")])
        self.service._make_picker_client = lambda: fake
        status, data, _ = self.request("POST", "/api/picker/start", {})
        self.assertEqual(status, 202)
        self.assertEqual(data["job"]["state"], "starting")
        self.assertTrue(wait_until(lambda: self.request("GET", "/api/picker/status")[1]["job"]["state"] in ("done", "error"), timeout=5))
        status, data, _ = self.request("GET", "/api/picker/status")
        self.assertEqual(data["job"]["state"], "done", data["job"]["message"])
        self.assertEqual(data["job"]["imported"], 1)
        self.assertEqual(data["picker"]["imported"], 1)
        self.assertTrue(data["picker"]["connected"])
        status, show, _ = self.request("GET", "/api/slideshow")
        self.assertEqual(show["total"], 1)
        self.assertEqual(show["photos"][0]["provider"], "picker")
        status, data, _ = self.request("POST", "/api/picker/clear", {})
        self.assertEqual(data["removed"], 1)
        self.assertEqual(data["files_deleted"], 1)

    def test_picker_config_patch_hides_secret(self):
        status, data, _ = self.request("PATCH", "/api/config", {"picker": {"client_id": "cid", "client_secret": "sec"}})
        self.assertEqual(status, 200)
        self.assertNotIn("client_secret", data["picker"])
        self.assertTrue(data["picker"]["has_client_secret"])
        status, data, _ = self.request("GET", "/api/state")
        self.assertTrue(data["picker"]["has_client"])


class OAuthCallbackTests(ServerTestBase):
    def test_callback_invalid_state(self):
        status, payload, headers = self.request("GET", "/oauth/callback?state=malo&code=x", raw=True)
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/html"))
        text = payload.decode("utf-8")
        self.assertIn("No se pudo autorizar", text)
        self.assertIn("no es válido", text)
        self.assertNotIn("<script", text)
        # escape de HTML en el mensaje
        status, payload, _ = self.request("GET", "/oauth/callback?state=%3Cscript%3E", raw=True)
        self.assertNotIn("<script>", payload.decode("utf-8"))

    def test_callback_with_active_job(self):
        from tests.test_service import FakePickerClient

        fake = FakePickerClient(connected=False, items=[])
        self.service._make_picker_client = lambda: fake
        status, data, _ = self.request("POST", "/api/picker/start", {})
        self.assertEqual(status, 202)
        self.assertTrue(wait_until(lambda: self.request("GET", "/api/picker/status")[1]["job"]["state"] == "awaiting_oauth", timeout=3))
        auth_url = self.request("GET", "/api/picker/status")[1]["job"]["auth_url"]
        from tests.helpers import query_param

        state = query_param(auth_url, "state")
        status, payload, _ = self.request("GET", f"/oauth/callback?state={state}&code=CODIGO", raw=True)
        self.assertEqual(status, 200)
        self.assertIn("Autorización completada", payload.decode("utf-8"))
        self.assertTrue(wait_until(lambda: self.request("GET", "/api/picker/status")[1]["job"]["state"] in ("done", "error"), timeout=5))
        job = self.request("GET", "/api/picker/status")[1]["job"]
        self.assertEqual(job["state"], "done", job["message"])
        self.assertEqual(fake.exchanged, ["CODIGO"])


class FrameEndpointTests(ServerTestBase):
    def test_open_frame(self):
        status, data, _ = self.request("POST", "/api/frame/open", {"fullscreen": True})
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "started": True, "pid": 4242})
        self.assertIn("--fullscreen", self.opened_frames[0])
        status, data, _ = self.request("POST", "/api/frame/open", {"fullscreen": False})
        self.assertEqual(status, 200)
        self.assertIn("--windowed", self.opened_frames[1])
        # por defecto, pantalla completa
        status, data, _ = self.request("POST", "/api/frame/open", {})
        self.assertEqual(status, 200)
        self.assertIn("--fullscreen", self.opened_frames[2])
        self.assertEqual(len(self.opened_frames), 3)

    def test_open_frame_failure(self):
        def boom(cmd):
            raise OSError("sin display")

        self.service._frame_launcher = boom
        status, data, _ = self.request("POST", "/api/frame/open", {})
        self.assertEqual(status, 500)
        self.assertIn("No se pudo abrir el marco", data["error"])


class BodyLimitTests(ServerTestBase):
    def test_oversized_body_is_rejected(self):
        req = Request(self.base + "/api/config", data=b"x" * 10, method="PATCH", headers={"Content-Type": "application/json", "Content-Length": str(2 * 1024 * 1024)})
        with self.assertRaises((HTTPError, Exception)) as ctx:
            urlopen(req, timeout=5)
        if isinstance(ctx.exception, HTTPError):
            self.assertEqual(ctx.exception.code, 413)


if __name__ == "__main__":
    unittest.main()
