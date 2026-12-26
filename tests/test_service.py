import copy
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

from backend.providers import shared_album
from backend.providers.picker import PickerError, picker_photo_id
from backend.service import PhotoFrameService, ServiceError
from tests.helpers import (
    FakeResponse,
    FakeSession,
    album_item,
    album_session,
    image_bytes,
    make_service,
    query_param,
    wait_until,
)

SHORT_URL = "https://photos.app.goo.gl/AbCd1234"


def weather_payload(temperature=21.4, code=2):
    return {"current": {"temperature_2m": temperature, "apparent_temperature": 20.0, "is_day": 1, "weather_code": code}}


class FakePickerClient:
    def __init__(self, connected=True, items=None, ready_after=1):
        self.has_client = True
        self.connected = connected
        self.auth_urls: list[str] = []
        self.exchanged: list[str] = []
        self.created = 0
        self.deleted: list[str] = []
        self.disconnected = False
        self.downloaded: list[str] = []
        self.items = items or []
        self.polls = 0
        self.ready_after = ready_after  # 0 = nunca listo (para cancelar)

    def status(self):
        return {"has_client": self.has_client, "connected": self.connected}

    def build_auth_url(self, state):
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({"state": state, "client_id": "cid"})
        self.auth_urls.append(url)
        return url

    def exchange_code(self, code):
        self.exchanged.append(code)
        self.connected = True
        return {"access_token": "AT", "refresh_token": "RT"}

    def create_session(self, max_items=2000):
        self.created += 1
        return {
            "id": "sess-1",
            "pickerUri": "https://photos.google.com/picker/sess-1",
            "pollingConfig": {"pollInterval": "1s", "timeoutIn": "60s"},
        }

    def get_session(self, session_id):
        self.polls += 1
        ready = self.ready_after > 0 and self.polls >= self.ready_after
        return {"id": session_id, "mediaItemsSet": ready}

    def list_media_items(self, session_id):
        return self.items

    def download_media(self, base_url, max_edge=2560):
        self.downloaded.append(base_url)
        if "FAIL" in base_url:
            raise PickerError("No se pudo descargar una foto (HTTP 404)")
        return image_bytes(640, 480), "image/jpeg"

    def delete_session(self, session_id):
        self.deleted.append(session_id)

    def disconnect(self):
        self.disconnected = True
        self.connected = False


def picker_photo(pid, base="https://lh3.googleusercontent.com/pw/FOTO", mime="image/jpeg", w=1600, h=1200):
    return {
        "id": pid,
        "type": "PHOTO",
        "createTime": "2024-05-01T10:00:00Z",
        "mediaFile": {"baseUrl": base, "mimeType": mime, "mediaFileMetadata": {"width": w, "height": h}},
    }


class AlbumTests(unittest.TestCase):
    def tearDown(self):
        env = getattr(self, "env", None)
        if env is not None:
            env.cleanup()

    def make_album_service(self, pages=None, tokens=None, **session_kwargs):
        pages = pages if pages is not None else [[album_item("a"), album_item("b")]]
        if tokens is None:
            tokens = [None] * len(pages)
        session = album_session(pages, tokens=tokens, **session_kwargs)
        self.session = session
        service, self.env = make_service(session)
        return service

    def test_add_album_and_sync_full_flow(self):
        service = self.make_album_service()
        album = service.add_album(SHORT_URL, start_sync=False)
        self.assertEqual(album["url"], SHORT_URL)
        self.assertTrue(album["id"].startswith("alb_"))
        self.assertEqual(album["photo_count"], 0)
        self.assertFalse(album["synced"])
        # config guardada
        saved = service.config.data
        self.assertEqual(saved["albums"][0]["url"], SHORT_URL)
        self.assertEqual(service.state()["photos"], 0)

        result = service.sync_album(album["id"])
        self.assertEqual(result["photos"], 2)
        self.assertEqual(result["title"], "Vacaciones")
        self.assertEqual(result["pages"], 1)
        self.assertTrue(result["complete"])
        self.assertEqual((result["added"], result["updated"], result["removed"]), (2, 0, 0))

        state = service.state()
        self.assertEqual(state["photos"], 2)
        self.assertEqual(state["shared_photos"], 2)
        self.assertEqual(state["picker_photos"], 0)
        self.assertTrue(state["has_photos"])
        self.assertTrue(state["ok"])
        self.assertEqual(state["backend_url"], "http://127.0.0.1:8765")
        a = state["albums"][0]
        self.assertEqual(a["title"], "Vacaciones")
        self.assertEqual(a["photo_count"], 2)
        self.assertTrue(a["synced"])
        self.assertIsNotNone(a["last_sync"])
        self.assertIsNone(a["last_error"])
        self.assertEqual(state["sync"]["running"], False)

        show = service.slideshow()
        self.assertEqual(show["total"], 2)
        self.assertEqual(show["revision"], service.library.revision)
        p = show["photos"][0]
        self.assertEqual(p["path"], "/img/" + p["id"])
        self.assertEqual(p["album"], "Vacaciones")
        self.assertEqual(p["provider"], "shared")
        self.assertEqual(show["appearance"]["slide_interval"], 20)
        self.assertEqual(len(show["appearance_rev"]), 10)

        # la imagen se sirve a través de la caché del servicio
        self.session.add("GET", "lh3.googleusercontent.com", FakeResponse(200, content=image_bytes(1200, 900), headers={"Content-Type": "image/jpeg"}))
        cache = service.image_cache
        cache._session = self.session  # en producción usa su propia sesión HTTP
        path, media = cache.get(service.library.get(p["id"]), 640)
        self.assertEqual(media, "image/jpeg")
        self.assertTrue(path.is_file())

        # re-sincronizar sin cambios
        again = service.sync_album(album["id"])
        self.assertEqual((again["added"], again["updated"], again["removed"]), (0, 2, 0))

    def test_add_album_validates_url(self):
        service = self.make_album_service()
        with self.assertRaises(ServiceError) as ctx:
            service.add_album("https://example.com/no-es-album", start_sync=False)
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(service.config.data["albums"], [])

    def test_duplicate_album_is_rejected(self):
        service = self.make_album_service()
        service.add_album(SHORT_URL, start_sync=False)
        with self.assertRaises(ServiceError) as ctx:
            service.add_album("photos.app.goo.gl/AbCd1234", start_sync=False)
        self.assertEqual(ctx.exception.status, 409)

    def test_remove_album(self):
        service = self.make_album_service()
        album = service.add_album(SHORT_URL, start_sync=False)
        service.sync_album(album["id"])
        result = service.remove_album(album["id"])
        self.assertEqual(result, {"removed": True, "photos_removed": 2})
        self.assertEqual(service.state()["photos"], 0)
        self.assertEqual(service.list_albums(), [])
        with self.assertRaises(ServiceError) as ctx:
            service.remove_album(album["id"])
        self.assertEqual(ctx.exception.status, 404)

    def test_add_album_starts_background_sync(self):
        service = self.make_album_service(pages=[[album_item("a"), album_item("b"), album_item("c")]], tokens=[None])
        album = service.add_album(SHORT_URL, start_sync=True)
        self.assertTrue(wait_until(lambda: service.state()["photos"] == 3 and not service.state()["sync"]["running"], timeout=5))
        listed = service.list_albums()[0]
        self.assertEqual(listed["id"], album["id"])
        self.assertEqual(listed["photo_count"], 3)
        self.assertEqual(listed["title"], "Vacaciones")
        self.assertTrue(listed["synced"])

    def test_sync_all_records_errors(self):
        session = FakeSession()
        session.add("GET", "photos.", FakeResponse(404, text="no existe"))
        service, self.env = make_service(session)
        album = service.add_album(SHORT_URL, start_sync=False)
        result = service.sync_all()
        self.assertFalse(result["ok"])
        self.assertIn(album["id"], result["errors"])
        state = service.state()
        self.assertIn(album["id"], state["sync"]["errors"])
        self.assertFalse(state["sync"]["running"])
        self.assertTrue(state["albums"][0]["last_error"])
        self.assertFalse(state["albums"][0]["synced"])

    def test_sync_album_async(self):
        service = self.make_album_service()
        album = service.add_album(SHORT_URL, start_sync=False)
        self.assertTrue(service.sync_album_async(album["id"]))
        self.assertTrue(wait_until(lambda: service.state()["photos"] == 2 and not service.state()["sync"]["running"], timeout=5))
        # Un álbum inexistente se rechaza de inmediato (404).
        with self.assertRaises(ServiceError) as ctx:
            service.sync_album_async("alb_inexistente")
        self.assertEqual(ctx.exception.status, 404)
        self.assertFalse(service.state()["sync"]["running"])
        # Un fallo de red en segundo plano queda anotado en el estado.
        self.session.add("GET", "photos.", FakeResponse(404, text="no"))
        self.assertTrue(service.sync_album_async(album["id"]))
        self.assertTrue(wait_until(lambda: not service.state()["sync"]["running"], timeout=5))
        state = service.state()
        self.assertIn(album["id"], state["sync"]["errors"])
        self.assertFalse(state["sync"]["running"])

    def test_second_sync_while_running_returns_false(self):
        service = self.make_album_service()
        album = service.add_album(SHORT_URL, start_sync=False)
        # Simulamos una sincronización en curso tomando el lock a mano.
        service._sync_lock.acquire()
        try:
            self.assertFalse(service.start_sync())
            self.assertFalse(service.sync_album_async(album["id"]))
        finally:
            service._sync_lock.release()

    def test_resync_on_image_error_refreshes_base_url(self):
        pages = [[album_item("a", url="https://lh3.googleusercontent.com/pw/VIEJA")]]
        service = self.make_album_service(pages)
        album = service.add_album(SHORT_URL, start_sync=False)
        service.sync_album(album["id"])
        photo = next(iter(service.library.photos.values()))
        self.assertEqual(photo["base_url"], "https://lh3.googleusercontent.com/pw/VIEJA")

        session2 = album_session([[album_item("a", url="https://lh3.googleusercontent.com/pw/NUEVA")]], tokens=[None])
        service._session = session2
        refreshed = service._resync_on_image_error(dict(photo))
        self.assertEqual(refreshed["base_url"], "https://lh3.googleusercontent.com/pw/NUEVA")
        # El throttling evita resincronizar dos veces seguidas (no hay más red).
        calls_after_first = len(session2.calls)
        cached = service._resync_on_image_error(dict(photo))
        self.assertEqual(cached["base_url"], "https://lh3.googleusercontent.com/pw/NUEVA")
        self.assertEqual(len(session2.calls), calls_after_first)
        # Una foto sin álbum (Picker) no dispara resincronización.
        self.assertIsNone(service._resync_on_image_error({"id": "pk_1", "provider": "picker"}))


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.service, self.env = make_service(FakeSession())

    def tearDown(self):
        self.env.cleanup()

    def test_public_config_shape(self):
        cfg = self.service.public_config()
        self.assertEqual(set(cfg), {"appearance", "appearance_rev", "weather", "weather_rev", "sync", "cache", "updates", "picker", "server", "version"})
        self.assertNotIn("albums", cfg)
        self.assertNotIn("client_secret", cfg["picker"])
        self.assertEqual(cfg["picker"], {"client_id": "", "has_client": False, "has_client_secret": False})
        self.assertEqual(cfg["server"], {"host": "127.0.0.1", "port": 8765})

    def test_update_config_and_appearance_rev(self):
        before = self.service.state()["appearance_rev"]
        result = self.service.update_config({"appearance": {"slide_interval": 45, "show_clock": False}})
        self.assertEqual(result["appearance"]["slide_interval"], 45)
        self.assertFalse(result["appearance"]["show_clock"])
        self.assertEqual(result["appearance"]["dim"], 0.35)
        after = self.service.state()["appearance_rev"]
        self.assertNotEqual(before, after)
        self.assertEqual(result["appearance_rev"], after)
        self.assertEqual(self.service.slideshow()["appearance"]["slide_interval"], 45)
        # persistido en disco
        reloaded, _ = None, None
        from backend.config import ConfigManager

        self.assertEqual(ConfigManager(self.env.paths.config_file).data["appearance"]["slide_interval"], 45)

    def test_update_config_rejects_bad_input(self):
        cases = [
            (None, 400),
            ([], 400),
            ({"albums": []}, 400),
            ({"server": {"port": 9999}}, 400),
            ({"appearance": "no"}, 400),
            ({"appearance": {"slide_interval": 1}}, 400),
            ({"weather": {"enabled": "sí"}}, 400),
        ]
        for patch, status in cases:
            with self.subTest(patch=patch):
                with self.assertRaises(ServiceError) as ctx:
                    self.service.update_config(patch)  # type: ignore[arg-type]
                self.assertEqual(ctx.exception.status, status)
        self.assertEqual(self.service.config.data["appearance"]["slide_interval"], 20)

    def test_picker_credentials_patch(self):
        cfg = self.service.update_config({"picker": {"client_id": " cid ", "client_secret": "sec"}})
        self.assertEqual(cfg["picker"], {"client_id": "cid", "has_client": True, "has_client_secret": True})
        # secreto vacío = conservar el guardado
        cfg = self.service.update_config({"picker": {"client_id": "cid", "client_secret": ""}})
        self.assertTrue(cfg["picker"]["has_client"])
        self.assertEqual(self.service.config.data["picker"]["client_secret"], "sec")
        # cambiar solo el id sin secreto se rechaza
        with self.assertRaises(ServiceError) as ctx:
            self.service.update_config({"picker": {"client_id": "otro"}})
        self.assertIn("secreto", ctx.exception.message)
        cfg = self.service.update_config({"picker": {"client_id": "otro", "client_secret": "nuevo"}})
        self.assertTrue(cfg["picker"]["has_client"])
        self.assertEqual(self.service.config.data["picker"], {"client_id": "otro", "client_secret": "nuevo"})

    def test_weather_config_and_rev(self):
        rev0 = self.service.state()["weather_rev"]
        cfg = self.service.update_config({"weather": {"enabled": True, "latitude": 40.4, "longitude": -3.7, "place": "Madrid"}})
        self.assertTrue(cfg["weather"]["enabled"])
        self.assertNotEqual(rev0, self.service.state()["weather_rev"])
        self.assertTrue(self.service.state()["weather_configured"])
        self.assertEqual(self.service.state()["weather_enabled"], True)


class WeatherServiceTests(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession()
        self.service, self.env = make_service(self.session)

    def tearDown(self):
        self.env.cleanup()

    def test_disabled_by_default(self):
        self.assertEqual(self.service.get_weather(), {"enabled": False})
        self.assertEqual(self.session.calls, [])
        self.assertFalse(self.service.state()["weather_configured"])

    def test_weather_through_service(self):
        self.service.update_config({"weather": {"enabled": True, "latitude": 40.4, "longitude": -3.7, "place": "Madrid"}})
        self.session.add("GET", "api.open-meteo.com", FakeResponse(200, json_data=weather_payload()))
        result = self.service.get_weather()
        self.assertTrue(result["available"])
        self.assertEqual(result["temperature"], 21.4)
        self.assertEqual(result["place"], "Madrid")
        self.assertEqual(result["icon"], "partly")

    def test_locate_weather(self):
        self.session.add("GET", "ipwho.is", FakeResponse(200, json_data={
            "success": True, "latitude": 40.4, "longitude": -3.7, "city": "Madrid", "region": "Madrid", "country": "España",
        }))
        result = self.service.locate_weather()
        self.assertEqual(result["place"], "Madrid, Madrid, España")
        self.assertEqual(result["latitude"], 40.4)

    def test_locate_weather_failure(self):
        self.session.add("GET", "ipwho.is", FakeResponse(500, text="no"))
        self.session.add("GET", "ipapi.co", FakeResponse(500, text="no"))
        with self.assertRaises(ServiceError) as ctx:
            self.service.locate_weather()
        self.assertEqual(ctx.exception.status, 502)


class FrameTests(unittest.TestCase):
    def test_open_frame_builds_command(self):
        calls = []
        service, env = make_service(FakeSession(), frame_launcher=lambda cmd: calls.append(cmd) or SimpleNamespace(pid=777))
        try:
            result = service.open_frame(fullscreen=True)
            self.assertEqual(result, {"started": True, "pid": 777})
            cmd = calls[0]
            self.assertEqual(cmd[0], sys.executable)
            self.assertTrue(cmd[1].endswith("/frame/main.py"))
            self.assertIn("--fullscreen", cmd)
            self.assertNotIn("--windowed", cmd)
            self.assertEqual(cmd[cmd.index("--backend-url") + 1], "http://127.0.0.1:8765")
            service.open_frame(fullscreen=False)
            self.assertIn("--windowed", calls[1])
            self.assertNotIn("--fullscreen", calls[1])
        finally:
            env.cleanup()


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        session = album_session([[album_item("a")]], tokens=[None])
        self.service, self.env = make_service(session)

    def tearDown(self):
        self.service._scheduler_stop.set()
        self.env.cleanup()

    def test_no_albums_does_nothing(self):
        self.assertFalse(self.service._maybe_periodic_sync())

    def test_recent_sync_is_not_repeated_and_stale_album_triggers_sync(self):
        album = self.service.add_album(SHORT_URL, start_sync=False)
        self.service.sync_album(album["id"])
        self.assertFalse(self.service._maybe_periodic_sync())
        old = time.time() - 10_000_000
        self.service.library.set_album_meta(album["id"], last_attempt=old, last_sync=old)
        self.assertTrue(self.service._maybe_periodic_sync())
        self.assertTrue(wait_until(lambda: not self.service.state()["sync"]["running"], timeout=5))
        # Con una sincronización ya en curso no se lanza otra.
        self.service.library.set_album_meta(album["id"], last_attempt=0, last_sync=0)
        self.service._sync_lock.acquire()
        try:
            self.assertFalse(self.service._maybe_periodic_sync())
        finally:
            self.service._sync_lock.release()

    def test_start_scheduler_is_idempotent_and_stops(self):
        self.service.start_scheduler()
        thread = self.service._scheduler_thread
        self.assertIsNotNone(thread)
        self.assertTrue(thread.is_alive())
        self.service.start_scheduler()
        self.assertIs(self.service._scheduler_thread, thread)
        self.service.stop_scheduler()
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())

class PickerJobTests(unittest.TestCase):
    def setUp(self):
        self.service, self.env = make_service(FakeSession())
        self.service.update_config({"picker": {"client_id": "cid", "client_secret": "sec"}})
        self.opened: list[str] = []
        self.service._open_browser = self.opened.append
        self.fake: FakePickerClient | None = None

    def tearDown(self):
        if self.service._picker_thread is not None:
            self.service.cancel_picker_job()
            wait_until(lambda: self.service._picker_thread is None, timeout=3)
        self.env.cleanup()

    def use_fake(self, **kwargs) -> FakePickerClient:
        self.fake = FakePickerClient(**kwargs)
        self.service._make_picker_client = lambda: self.fake
        return self.fake

    def test_initial_picker_state(self):
        overview = self.service.picker_overview()
        self.assertEqual(overview["job"]["state"], "idle")
        self.assertEqual(overview["picker"], {"has_client": True, "connected": False, "imported": 0})
        state = self.service.state()["picker"]
        self.assertEqual(state["job"]["state"], "idle")

    def test_start_without_credentials_is_rejected(self):
        service, env = make_service(FakeSession())
        try:
            with self.assertRaises(ServiceError) as ctx:
                service.start_picker_job()
            self.assertEqual(ctx.exception.status, 400)
            self.assertIn("ID de cliente", ctx.exception.message)
            self.assertEqual(service.picker_job()["state"], "idle")
        finally:
            env.cleanup()

    def test_picker_job_imports_photos_and_reports(self):
        items = [
            picker_photo("API_1"),
            {"id": "VID_1", "type": "VIDEO", "mediaFile": {"baseUrl": "https://lh3.googleusercontent.com/pw/VIDEO", "mimeType": "video/mp4"}},
            picker_photo("API_FAIL", base="https://lh3.googleusercontent.com/pw/FAIL", mime="image/png"),
            picker_photo("API_2", mime="image/png", w=800, h=600),
        ]
        fake = self.use_fake(items=items)
        self.assertTrue(self.service.start_picker_job()["state"] in ("starting", "creating", "awaiting_pick"))
        self.assertTrue(wait_until(lambda: self.service.picker_job()["state"] in ("done", "error"), timeout=5))
        job = self.service.picker_job()
        self.assertEqual(job["state"], "done", job["message"])
        self.assertEqual((job["total"], job["imported"], job["skipped"], job["failures"]), (3, 2, 1, 1))
        self.assertIn("Se importaron 2 fotos", job["message"])
        self.assertIn("omitieron 1", job["message"])
        self.assertIn("1 foto(s) no se pudieron descargar", job["message"])
        self.assertIsNone(job["picker_url"])
        self.assertIsNotNone(job["finished_at"])
        self.assertEqual(fake.created, 1)
        self.assertEqual(fake.deleted, ["sess-1"])
        self.assertEqual(self.opened, ["https://photos.google.com/picker/sess-1"])

        self.assertEqual(self.service.library.count("picker"), 2)
        self.assertEqual(self.service.state()["picker"]["job"]["state"], "done")
        overview = self.service.picker_overview()
        self.assertEqual(overview["picker"], {"has_client": True, "connected": True, "imported": 2})
        self.assertEqual(overview["job"]["state"], "done")

        photos = {p["id"]: p for p in self.service.library.slideshow_photos()}
        pid1 = picker_photo_id("API_1")
        pid2 = picker_photo_id("API_2")
        self.assertEqual(set(photos), {pid1, pid2})
        self.assertEqual(photos[pid1]["provider"], "picker")
        self.assertEqual(photos[pid1]["album"], "Google Fotos")
        self.assertEqual(photos[pid2]["path"], "/img/" + pid2)
        record = self.service.library.get(pid1)
        self.assertEqual(record["local_file"], pid1 + ".jpg")
        self.assertEqual(record["mime"], "image/jpeg")
        self.assertEqual((record["width"], record["height"]), (1600, 1200))
        self.assertEqual(record["date"], 1714557600000)  # 2024-05-01T10:00:00Z en ms
        local = self.env.paths.library_dir / record["local_file"]
        self.assertTrue(local.is_file())
        self.assertEqual(local.stat().st_mode & 0o777, 0o600)
        record2 = self.service.library.get(pid2)
        self.assertEqual(record2["local_file"], pid2 + ".png")
        self.assertTrue((self.env.paths.library_dir / record2["local_file"]).is_file())

        # la imagen local se sirve desde la caché sin red
        path, media = self.service.image_cache.get(record, 320)
        self.assertEqual(media, "image/jpeg")
        self.assertTrue(path.is_file())

        # y el borrado de fotos importadas limpia biblioteca y ficheros
        result = self.service.clear_picker_photos()
        self.assertEqual(result, {"removed": 2, "files_deleted": 2})
        self.assertEqual(self.service.library.count("picker"), 0)
        self.assertFalse(local.exists())

    def test_picker_job_oauth_flow(self):
        fake = self.use_fake(connected=False, items=[picker_photo("API_9")])
        self.service.start_picker_job()
        self.assertTrue(wait_until(lambda: self.service.picker_job()["state"] == "awaiting_oauth", timeout=3))
        job = self.service.picker_job()
        self.assertTrue(job["auth_url"].startswith("https://accounts.google.com/o/oauth2/v2/auth?"))
        self.assertEqual(self.opened[0], job["auth_url"])
        state_param = query_param(job["auth_url"], "state")
        self.assertTrue(state_param)

        # estado incorrecto: se rechaza sin tocar el job
        ok, message = self.service.handle_oauth_callback({"state": "incorrecto", "code": "c"})
        self.assertFalse(ok)
        self.assertIn("no es válido", message)
        self.assertEqual(self.service.picker_job()["state"], "awaiting_oauth")
        self.assertEqual(fake.exchanged, [])

        ok, message = self.service.handle_oauth_callback({"state": state_param, "code": "CODIGO-123"})
        self.assertTrue(ok)
        self.assertIn("Autorización recibida", message)
        self.assertTrue(wait_until(lambda: self.service.picker_job()["state"] in ("done", "error"), timeout=5))
        job = self.service.picker_job()
        self.assertEqual(job["state"], "done", job["message"])
        self.assertEqual(job["imported"], 1)
        self.assertEqual(fake.exchanged, ["CODIGO-123"])
        # la URL de selección también se abrió en el navegador
        self.assertEqual(self.opened, [fake.auth_urls[0], "https://photos.google.com/picker/sess-1"])
        self.assertEqual(self.service.library.count("picker"), 1)

    def test_picker_job_denied_authorization(self):
        fake = self.use_fake(connected=False)
        self.service.start_picker_job()
        self.assertTrue(wait_until(lambda: self.service.picker_job()["state"] == "awaiting_oauth", timeout=3))
        state_param = query_param(self.service.picker_job()["auth_url"], "state")
        ok, message = self.service.handle_oauth_callback({"state": state_param, "error": "access_denied"})
        self.assertTrue(ok)
        self.assertIn("denegado", message)
        self.assertTrue(wait_until(lambda: self.service.picker_job()["state"] == "error", timeout=3))
        job = self.service.picker_job()
        self.assertIn("denegó el acceso", job["message"])
        self.assertEqual(fake.created, 0)
        self.assertFalse(fake.disconnected)

    def test_picker_job_cancel_and_conflict(self):
        fake = self.use_fake(connected=True, ready_after=0)
        self.service.start_picker_job()
        self.assertTrue(wait_until(lambda: self.service.picker_job()["state"] == "awaiting_pick", timeout=3))
        with self.assertRaises(ServiceError) as ctx:
            self.service.start_picker_job()
        self.assertEqual(ctx.exception.status, 409)
        with self.assertRaises(ServiceError) as ctx:
            self.service.clear_picker_photos()
        self.assertEqual(ctx.exception.status, 409)
        with self.assertRaises(ServiceError) as ctx:
            self.service.disconnect_picker()
        self.assertEqual(ctx.exception.status, 409)
        self.service.cancel_picker_job()
        self.assertTrue(wait_until(lambda: self.service.picker_job()["state"] == "error", timeout=3))
        self.assertEqual(self.service.picker_job()["message"], "Selección cancelada.")
        self.assertEqual(fake.deleted, ["sess-1"])
        self.assertTrue(wait_until(lambda: self.service._picker_thread is None, timeout=3))
        # tras terminar se puede volver a empezar
        self.assertEqual(self.service.picker_overview()["job"]["state"], "error")

    def test_picker_auth_error_disconnects_and_reports(self):
        class AuthFailClient(FakePickerClient):
            def create_session(self, max_items=2000):
                from backend.providers.picker import PickerAuthError

                raise PickerAuthError("La autorización de Google caducó o fue revocada. Vuelve a conectar.")

        fake = AuthFailClient(connected=True)
        self.service._make_picker_client = lambda: fake
        self.service.start_picker_job()
        self.assertTrue(wait_until(lambda: self.service.picker_job()["state"] in ("error", "done"), timeout=3))
        job = self.service.picker_job()
        self.assertEqual(job["state"], "error")
        self.assertIn("caducó", job["message"])
        self.assertTrue(fake.disconnected)

    def test_disconnect_picker(self):
        fake = self.use_fake(connected=True)
        summary = self.service.disconnect_picker()
        self.assertTrue(fake.disconnected)
        self.assertEqual(summary["connected"], False)
        self.assertEqual(summary["has_client"], True)

    def test_clear_picker_photos_ignores_path_traversal(self):
        self.env.paths.library_dir.mkdir(parents=True, exist_ok=True)
        outside = self.env.root / "evil.txt"
        outside.write_text("no borrar", encoding="utf-8")
        inside = self.env.paths.library_dir / "evil.txt"
        inside.write_text("borrar", encoding="utf-8")
        (self.env.paths.library_dir / "pk_ok.jpg").write_bytes(b"foto")
        self.service.library.upsert_picker_photos([
            {"id": "pk_ok", "provider": "picker", "local_file": "pk_ok.jpg"},
            {"id": "pk_bad", "provider": "picker", "local_file": "../evil.txt"},
        ])
        result = self.service.clear_picker_photos()
        self.assertEqual(result["removed"], 2)
        # Solo se borra dentro del directorio de fotos importadas; nunca fuera.
        self.assertEqual(result["files_deleted"], 2)
        self.assertTrue(outside.exists())
        self.assertFalse(inside.exists())
        self.assertFalse((self.env.paths.library_dir / "pk_ok.jpg").exists())


if __name__ == "__main__":
    unittest.main()
