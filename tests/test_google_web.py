import json
import os
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from backend.imagecache import ImageCache
from backend.paths import Paths
from backend.providers import google_web
from backend.providers.google_web import (
    GoogleWebAuthError,
    GoogleWebCancelled,
    GoogleWebClient,
    GoogleWebError,
    WebLibraryScan,
    WebPhoto,
    load_session_file,
    remove_session_file,
    save_session_file,
)
from backend.service import PhotoFrameService, ServiceError
from backend.store import Library
from tests.helpers import (
    FakeResponse,
    FakeSession,
    TempEnv,
    image_bytes,
    make_service,
    wait_until,
)

GLOBAL_DATA = {
    "FdrFJe": "123456",
    "cfb2h": "bl-fake",
    "SNlM0e": "AT-TOKEN",
    "Im6cmf": "/_/PhotosUi",
    "oPEP7c": "persona@example.com",
}

WEB_COOKIES = [
    {"name": "SID", "value": "sid-value", "domain": ".google.com", "path": "/", "secure": True},
    {"name": "SAPISID", "value": "sap-value", "domain": ".google.com", "path": "/", "secure": True},
    {"name": "HSID", "value": "hs-value", "domain": "photos.google.com", "path": "/", "http_only": True},
]


def main_html(global_data=None, *, with_script=True):
    data = dict(GLOBAL_DATA if global_data is None else global_data)
    script = ""
    if with_script:
        script = (
            '<script data-id="_gd">window.WIZ_global_data = '
            + json.dumps(data)
            + ";</script>"
        )
    return f"<!doctype html><html><head>{script}</head><body>Fotos</body></html>"


def library_item(
    key,
    *,
    url="https://photos.fife.usercontent.google.com/pw/ABC",
    width=4000,
    height=3000,
    ts=1_700_000_000_000,
    video=False,
    suffix="=w4000-h3000-k-no",
    ext_at=9,
):
    ext = {"15": 123}
    if video:
        ext["76647426"] = [1500]
    item = [key, [url + suffix, width, height], ts, key + "-dedup", 0, ts, None, None, None]
    while len(item) < ext_at:
        item.append(None)
    item.append(ext)
    return item


def batch_body(items, next_token=None, *, rpcid="lcxiM", error=None, raw_data=None):
    if error is not None:
        entry = ["er", error, None, None, None, None, "generic"]
        return ")]}'\n\n" + json.dumps([entry]) + "\n"
    inner = raw_data if raw_data is not None else json.dumps([items, next_token, None])
    entry = ["wrb.fr", rpcid, inner, None, None, None, "generic"]
    return ")]}'\n\n" + json.dumps([entry]) + "\n"


def batch_response(items, next_token=None, **kwargs):
    return FakeResponse(200, text=batch_body(items, next_token, **kwargs))


def web_session(pages, *, html=None, tokens=None, url="https://photos.google.com/", status_get=200, rpc_responses=None):
    """FakeSession para la API web: pages = lista de listas de items; tokens = siguiente token por página."""
    if tokens is None:
        tokens = [None] * len(pages)
    session = FakeSession()
    if html is None:
        html = main_html()
    session.add(
        "GET",
        "photos.google.com",
        FakeResponse(status_get, text=html, url=url, headers={"Content-Type": "text/html"}),
    )
    state = {"index": 0}

    def handler(request_url, **kwargs):
        if rpc_responses is not None:
            response = rpc_responses.pop(0) if len(rpc_responses) > 1 else rpc_responses[0]
            if isinstance(response, BaseException):
                raise response
            return response
        index = state["index"]
        state["index"] += 1
        if index >= len(pages):
            return batch_response([], None)
        return batch_response(pages[index], tokens[index])

    session.add("POST", "batchexecute", handler)
    return session


def make_web_client(session, **kwargs):
    kwargs.setdefault("min_interval", 0.0)
    kwargs.setdefault("jitter", 0.0)
    return GoogleWebClient(WEB_COOKIES, user_agent="UA-PRUEBA", session=session, **kwargs)


class FakeWebClient:
    def __init__(self, photos=None, *, error=None, email="persona@example.com", delay=0.0):
        self.photos = list(photos) if photos is not None else [
            WebPhoto("key-1", "https://photos.fife.usercontent.google.com/pw/UNO", 4000, 3000, 1_700_000_000_000),
            WebPhoto("key-2", "https://lh3.googleusercontent.com/pw/DOS", 1200, 1600, None),
        ]
        self.error = error
        self.email = email
        self.delay = delay
        self.calls = 0

    def list_photos(self, *, progress=None, cancel=None, **kwargs):
        self.calls += 1
        if self.delay:
            if cancel is not None and cancel.wait(self.delay):
                raise GoogleWebCancelled("Sincronización cancelada.")
            else:
                time.sleep(self.delay)
        if self.error is not None:
            raise self.error
        if cancel is not None and cancel.is_set():
            raise GoogleWebCancelled("Sincronización cancelada.")
        if progress is not None:
            progress(len(self.photos), 1)
        return WebLibraryScan(photos=list(self.photos), complete=True, pages=1, email=self.email)


class BlockingWebClient:
    def __init__(self):
        self.email = None
        self.started = threading.Event()
        self.calls = 0

    def list_photos(self, *, progress=None, cancel=None, **kwargs):
        self.calls += 1
        self.started.set()
        if cancel is not None:
            cancel.wait(5.0)
        raise GoogleWebCancelled("Sincronización cancelada.")


# ---------------------------------------------------------------------------
# Proveedor
# ---------------------------------------------------------------------------

class GoogleWebParsingTests(unittest.TestCase):
    def test_parse_main_page_from_gd_script_and_fallback(self):
        self.assertEqual(google_web.parse_main_page(main_html()), GLOBAL_DATA)
        fallback = '<html><script>window.WIZ_global_data = {"FdrFJe":"1","SNlM0e":"x"};</script></html>'
        self.assertEqual(google_web.parse_main_page(fallback), {"FdrFJe": "1", "SNlM0e": "x"})
        self.assertIsNone(google_web.parse_main_page("<html><body>Iniciar sesión</body></html>"))

    def test_parse_library_item_photo_and_video(self):
        photo = google_web.parse_library_item(library_item("k1"))
        self.assertIsNotNone(photo)
        self.assertEqual(photo.media_key, "k1")
        self.assertEqual(photo.base_url, "https://photos.fife.usercontent.google.com/pw/ABC")
        self.assertEqual((photo.width, photo.height), (4000, 3000))
        self.assertEqual(photo.captured_ms, 1_700_000_000_000)
        self.assertIsNone(google_web.parse_library_item(library_item("vid", video=True)))
        # El diccionario de extensiones también puede venir al final en otra posición.
        self.assertIsNone(google_web.parse_library_item(library_item("vid2", video=True, ext_at=14)))
        self.assertIsNone(google_web.parse_library_item(library_item("bad", url="http://inseguro.example/x", suffix="")))
        self.assertIsNone(google_web.parse_library_item(library_item("bad2", url="https://evil.example/x", suffix="")))
        self.assertIsNone(google_web.parse_library_item(["sin-url"]))

    def test_parse_library_page(self):
        photos, token, skipped = google_web.parse_library_page(
            [[library_item("a"), library_item("b", video=True), "basura"], "tok-2", 123]
        )
        self.assertEqual([p.media_key for p in photos], ["a"])
        self.assertEqual(token, "tok-2")
        self.assertEqual(skipped, 2)
        photos, token, skipped = google_web.parse_library_page([[], "", None])
        self.assertEqual((photos, token, skipped), ([], None, 0))
        with self.assertRaises(GoogleWebError):
            google_web.parse_library_page({"no": "es lista"})

    def test_sanitize_cookies(self):
        clean = google_web.sanitize_cookies(WEB_COOKIES)
        self.assertEqual(len(clean), 3)
        self.assertEqual(clean[0]["domain"], ".google.com")
        # Duplicados por (nombre, dominio, ruta): gana el último valor.
        cookies = WEB_COOKIES[:1] + [dict(WEB_COOKIES[0], value="nuevo")]
        clean = google_web.sanitize_cookies(cookies)
        self.assertEqual(len(clean), 1)
        self.assertEqual(clean[0]["value"], "nuevo")
        for bad in ([], "x", [{"name": "SID"}], [{"name": "mal nombre", "value": "x"}],
                    [{"name": "SID", "value": "x", "domain": "https://evil.example"}],
                    [{"name": "NID", "value": "solo-preferencias"}]):
            with self.assertRaises(GoogleWebError):
                google_web.sanitize_cookies(bad)

    def test_cookie_header_only_sends_google_cookies(self):
        cookies = [
            {"name": "SID", "value": "a", "domain": ".google.com", "path": "/"},
            {"name": "OTRA", "value": "b", "domain": "accounts.google.com", "path": "/"},
            {"name": "FOTO", "value": "c", "domain": "photos.google.com", "path": "/"},
            {"name": "MALA", "value": "d", "domain": "example.com", "path": "/"},
        ]
        self.assertEqual(google_web.cookie_header(cookies), "SID=a; FOTO=c")

    def test_session_file_roundtrip_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "web_session.json"
            self.assertIsNone(load_session_file(path))
            save_session_file(path, WEB_COOKIES, "UA-X")
            mode = stat.S_IMODE(path.stat().st_mode)
            self.assertEqual(mode, 0o600)
            loaded = load_session_file(path)
            self.assertEqual(loaded["user_agent"], "UA-X")
            self.assertEqual(len(loaded["cookies"]), 3)
            self.assertEqual(loaded["cookies"][0]["name"], "SID")
            # Archivo corrupto o sin cookies de sesión → None
            path.write_text("{no-es-json", encoding="utf-8")
            self.assertIsNone(load_session_file(path))
            path.write_text(json.dumps({"cookies": [{"name": "NID", "value": "x"}]}), encoding="utf-8")
            self.assertIsNone(load_session_file(path))
            remove_session_file(path)
            self.assertFalse(path.exists())
            remove_session_file(path)  # no falla si ya no existe


class GoogleWebClientTests(unittest.TestCase):
    def test_list_photos_paginates_and_builds_requests(self):
        pages = [[library_item("a"), library_item("b")], [library_item("c"), library_item("v", video=True)]]
        session = web_session(pages, tokens=["TOK-2", None])
        client = make_web_client(session)
        progress: list[tuple[int, int]] = []
        scan = client.list_photos(progress=lambda found, p: progress.append((found, p)))
        self.assertEqual([p.media_key for p in scan.photos], ["a", "b", "c"])
        self.assertTrue(scan.complete)
        self.assertEqual(scan.pages, 2)
        self.assertEqual(scan.skipped, 1)
        self.assertIn("Se omitieron 1", scan.warning)
        self.assertEqual(scan.email, "persona@example.com")
        self.assertEqual(progress, [(2, 1), (3, 2)])
        self.assertEqual(session.count("GET"), 1)
        self.assertEqual(session.count("POST"), 2)
        first_post = [c for c in session.calls if c[0] == "POST"][0]
        url, kwargs = first_post[1], first_post[2]
        self.assertIn("/_/PhotosUi/data/batchexecute", url)
        self.assertEqual(kwargs["params"]["rpcids"], "lcxiM")
        self.assertEqual(kwargs["params"]["f.sid"], "123456")
        self.assertEqual(kwargs["params"]["bl"], "bl-fake")
        self.assertEqual(kwargs["params"]["rt"], "c")
        self.assertEqual(kwargs["params"]["source-path"], "/")
        self.assertIn("at=AT-TOKEN", kwargs["data"])
        self.assertIn("lcxiM", kwargs["data"])
        self.assertEqual(kwargs["headers"]["Cookie"], "SID=sid-value; SAPISID=sap-value; HSID=hs-value")
        self.assertEqual(kwargs["headers"]["User-Agent"], "UA-PRUEBA")
        self.assertEqual(kwargs["headers"]["X-Same-Domain"], "1")
        # La segunda página lleva el token devuelto por la primera.
        second_post = [c for c in session.calls if c[0] == "POST"][1]
        self.assertIn("TOK-2", second_post[2]["data"])
        get_call = [c for c in session.calls if c[0] == "GET"][0]
        self.assertEqual(get_call[2]["headers"]["Cookie"], "SID=sid-value; SAPISID=sap-value; HSID=hs-value")

    def test_list_photos_deduplicates_and_limits(self):
        pages = [[library_item("a"), library_item("a"), library_item("b")]]
        session = web_session(pages, tokens=[None])
        scan = make_web_client(session).list_photos(max_photos=2)
        self.assertEqual([p.media_key for p in scan.photos], ["a", "b"])
        self.assertFalse(scan.complete)
        self.assertIn("límite de 2", scan.warning)
        # Se detiene en cuanto alcanza el límite, sin pedir más páginas.
        self.assertEqual(session.count("POST"), 1)

    def test_max_pages_marks_incomplete(self):
        session = web_session([[library_item("a")], [library_item("b")]], tokens=["T2", "T3"])
        scan = make_web_client(session).list_photos(max_pages=1)
        self.assertEqual([p.media_key for p in scan.photos], ["a"])
        self.assertFalse(scan.complete)
        self.assertIn("1 páginas", scan.warning)
        self.assertEqual(session.count("POST"), 1)

    def test_repeated_page_token_stops(self):
        session = web_session([[library_item("a")], [library_item("b")]], tokens=["MISMO", "MISMO"])
        scan = make_web_client(session).list_photos()
        self.assertEqual([p.media_key for p in scan.photos], ["a", "b"])
        self.assertTrue(scan.complete)
        self.assertEqual(session.count("POST"), 2)

    def test_cancel_before_and_during_listing(self):
        cancel = threading.Event()
        cancel.set()
        session = web_session([[library_item("a")]])
        with self.assertRaises(GoogleWebCancelled):
            make_web_client(session).list_photos(cancel=cancel)
        self.assertEqual(session.count("POST"), 0)

        session = web_session([[library_item("a")], [library_item("b")]], tokens=["T2", None])
        cancel = threading.Event()

        def progress(found, pages):
            cancel.set()

        with self.assertRaises(GoogleWebCancelled):
            make_web_client(session).list_photos(progress=progress, cancel=cancel)
        self.assertEqual(session.count("POST"), 1)

    def test_expired_session_is_detected(self):
        session = web_session([], url="https://accounts.google.com/ServiceLogin?continue=x")
        with self.assertRaises(GoogleWebAuthError):
            make_web_client(session).list_photos()
        self.assertEqual(session.count("POST"), 0)

        session = web_session([], html="<html><body>Inicia sesión</body></html>")
        with self.assertRaises(GoogleWebAuthError):
            make_web_client(session).list_photos()

        # Página sin token CSRF (sesión incompleta)
        session = web_session([], html=main_html({"FdrFJe": "1"}))
        with self.assertRaises(GoogleWebAuthError):
            make_web_client(session).list_photos()

        # La ruta de la API debe ser local a photos.google.com.
        session = web_session([], html=main_html(dict(GLOBAL_DATA, Im6cmf="https://evil.example/")))
        with self.assertRaises(GoogleWebError) as ctx:
            make_web_client(session).list_photos()
        self.assertNotIsInstance(ctx.exception, GoogleWebAuthError)

    def test_rpc_auth_and_errors(self):
        login_html = FakeResponse(200, text="<html>Sign in - Google Accounts</html>")
        session = web_session([], rpc_responses=[login_html])
        with self.assertRaises(GoogleWebAuthError):
            make_web_client(session).list_photos()

        for status in (401, 403):
            session = web_session([], rpc_responses=[FakeResponse(status, text="no")])
            with self.assertRaises(GoogleWebAuthError):
                make_web_client(session).list_photos()

        session = web_session([], rpc_responses=[batch_response([], error=401)])
        with self.assertRaises(GoogleWebAuthError):
            make_web_client(session).list_photos()

        session = web_session([], rpc_responses=[batch_response([], error=500)])
        with self.assertRaises(GoogleWebError):
            make_web_client(session).list_photos()

        session = web_session([], rpc_responses=[FakeResponse(429, text="slow down")])
        with self.assertRaises(GoogleWebError) as ctx:
            make_web_client(session).list_photos()
        self.assertIn("limitado", str(ctx.exception))

        # Respuesta 200 sin sobres wrb.fr ni HTML de login → error genérico.
        session = web_session([], rpc_responses=[FakeResponse(200, text=")]}'\n\n[]\n")])
        with self.assertRaises(GoogleWebError) as ctx:
            make_web_client(session).list_photos()
        self.assertNotIsInstance(ctx.exception, GoogleWebAuthError)

    def test_rpc_retries_on_5xx_and_network_errors(self):
        sleeps: list[float] = []
        good = batch_response([library_item("a")])
        session = web_session([], rpc_responses=[FakeResponse(502, text="bad gateway"), good])
        scan = make_web_client(session, sleep=sleeps.append).list_photos()
        self.assertEqual([p.media_key for p in scan.photos], ["a"])
        self.assertEqual(session.count("POST"), 2)
        self.assertTrue(sleeps)

        session = web_session([], rpc_responses=[__import__("requests").ConnectionError("sin red"), good])
        scan = make_web_client(session, sleep=lambda s: None).list_photos()
        self.assertEqual([p.media_key for p in scan.photos], ["a"])

        session = web_session([], rpc_responses=[FakeResponse(500, text="x")])
        with self.assertRaises(GoogleWebError):
            make_web_client(session, sleep=lambda s: None).list_photos()
        self.assertEqual(session.count("POST"), 3)

    def test_network_error_on_bootstrap(self):
        import requests

        session = FakeSession()
        session.add("GET", "photos.google.com", requests.ConnectionError("sin red"))
        with self.assertRaises(GoogleWebError) as ctx:
            make_web_client(session).list_photos()
        self.assertIn("No se pudo conectar", str(ctx.exception))


# ---------------------------------------------------------------------------
# Biblioteca: fuentes separadas
# ---------------------------------------------------------------------------

class LibraryProviderTests(unittest.TestCase):
    def test_replace_album_only_removes_photos_of_its_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "library.json", Path(tmp) / "picker")
            shared = {"id": "sh_1", "provider": "shared", "album_id": "x"}
            web_a = {"id": "gw_a", "provider": "google_web", "album_id": "x"}
            web_b = {"id": "gw_b", "provider": "google_web", "album_id": "x"}
            lib.replace_album("x", {"title": "S"}, [shared, web_a], provider="shared")
            counts = lib.replace_album("x", {"title": "W"}, [web_b], provider="google_web")
            self.assertEqual(counts, {"added": 1, "updated": 0, "removed": 1})
            self.assertIsNotNone(lib.get("sh_1"))
            self.assertIsNone(lib.get("gw_a"))
            self.assertIsNotNone(lib.get("gw_b"))


# ---------------------------------------------------------------------------
# Servicio
# ---------------------------------------------------------------------------

class WebServiceTests(unittest.TestCase):
    def setUp(self):
        self.service, self.env = make_service(FakeSession())
        self.fake = FakeWebClient()
        self.service._make_web_client = lambda: self.fake

    def tearDown(self):
        try:
            if load_session_file(self.service.paths.web_session_file) is not None:
                self.service.disconnect_web()
            thread = self.service._web_sync_thread
            if thread is not None and thread.is_alive():
                self.service._web_sync_cancel and self.service._web_sync_cancel.set()
                thread.join(timeout=5)
        finally:
            self.env.cleanup()

    def wait_sync(self, timeout=5.0):
        self.assertTrue(
            wait_until(lambda: not self.service.web_overview()["syncing"], timeout=timeout),
            "la sincronización web no terminó",
        )

    def test_initial_state(self):
        overview = self.service.web_overview()
        self.assertFalse(overview["connected"])
        self.assertEqual(overview["photo_count"], 0)
        self.assertFalse(overview["syncing"])
        state = self.service.state()
        self.assertEqual(state["web_photos"], 0)
        self.assertFalse(state["web"]["connected"])
        self.assertEqual(self.fake.calls, 0)

    def test_save_session_syncs_whole_library(self):
        overview = self.service.save_web_session(WEB_COOKIES, "UA-PRUEBA")
        self.assertTrue(overview["connected"])
        self.wait_sync()
        overview = self.service.web_overview()
        self.assertEqual(overview["photo_count"], 2)
        self.assertEqual(overview["account"], "persona@example.com")
        self.assertIsNone(overview["last_error"])
        self.assertIsNotNone(overview["last_sync"])
        self.assertEqual(self.fake.calls, 1)
        saved = load_session_file(self.service.paths.web_session_file)
        self.assertEqual(saved["user_agent"], "UA-PRUEBA")
        self.assertEqual({c["name"] for c in saved["cookies"]}, {"SID", "SAPISID", "HSID"})
        slideshow = self.service.slideshow()
        self.assertEqual(slideshow["total"], 2)
        providers = {p["provider"] for p in slideshow["photos"]}
        self.assertEqual(providers, {"google_web"})
        for photo in slideshow["photos"]:
            self.assertTrue(photo["id"].startswith("gw_"))
            self.assertEqual(photo["album"], "Google Fotos")
            self.assertEqual(photo["path"], "/img/" + photo["id"])
        self.assertEqual(slideshow["photos"][0]["date"], 1_700_000_000_000)
        self.assertEqual(self.service.state()["web_photos"], 2)

    def test_invalid_session_is_rejected_without_saving(self):
        for bad in (None, [], [{"name": "NID", "value": "x"}], [{"name": "SID", "value": "x", "domain": "mal dominio"}]):
            with self.assertRaises(ServiceError) as ctx:
                self.service.save_web_session(bad, "UA")
            self.assertEqual(ctx.exception.status, 400)
        self.assertFalse(self.service.web_overview()["connected"])
        self.assertEqual(self.fake.calls, 0)

    def test_auth_error_keeps_previous_photos_and_reports(self):
        self.service.save_web_session(WEB_COOKIES, "UA")
        self.wait_sync()
        self.assertEqual(self.service.web_overview()["photo_count"], 2)
        self.fake.error = GoogleWebAuthError("La sesión de Google Fotos ha caducado.")
        self.service.save_web_session(WEB_COOKIES, "UA")
        self.wait_sync()
        overview = self.service.web_overview()
        self.assertIn("caducado", overview["last_error"])
        self.assertEqual(overview["photo_count"], 2)  # no se borran las fotos anteriores
        self.assertTrue(overview["connected"])
        # Al volver a sincronizar con éxito se limpia el error.
        self.fake.error = None
        self.service.start_web_sync()
        self.wait_sync()
        overview = self.service.web_overview()
        self.assertIsNone(overview["last_error"])
        self.assertEqual(overview["photo_count"], 2)

    def test_start_sync_without_session_is_rejected(self):
        with self.assertRaises(ServiceError) as ctx:
            self.service.start_web_sync()
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("sesión", ctx.exception.message.lower())

    def test_disconnect_removes_cookies_and_photos(self):
        self.service.save_web_session(WEB_COOKIES, "UA")
        self.wait_sync()
        result = self.service.disconnect_web()
        self.assertTrue(result["disconnected"])
        self.assertEqual(result["photos_removed"], 2)
        self.assertFalse(self.service.web_overview()["connected"])
        self.assertEqual(self.service.web_overview()["photo_count"], 0)
        self.assertEqual(self.service.slideshow()["total"], 0)
        self.assertIsNone(self.service.library.album_meta("google_web"))
        self.assertFalse(self.service.paths.web_session_file.exists())
        # Desconectar de nuevo no falla.
        result = self.service.disconnect_web()
        self.assertTrue(result["disconnected"])
        self.assertEqual(result["photos_removed"], 0)

    def test_disconnect_cancels_running_sync(self):
        blocking = BlockingWebClient()
        self.service._make_web_client = lambda: blocking
        self.service.save_web_session(WEB_COOKIES, "UA")
        self.assertTrue(blocking.started.wait(3.0))
        self.assertTrue(self.service.web_overview()["syncing"])
        started = time.time()
        result = self.service.disconnect_web()
        self.assertLess(time.time() - started, 3.0)
        self.assertTrue(result["disconnected"])
        self.assertFalse(self.service.web_overview()["syncing"])
        self.assertFalse(self.service.web_overview()["connected"])
        self.assertEqual(self.service.web_overview()["photo_count"], 0)

    def test_sync_all_includes_web_source(self):
        self.service.save_web_session(WEB_COOKIES, "UA")
        self.wait_sync()
        result = self.service.sync_all()
        self.assertTrue(result["ok"])
        self.assertIn("google_web", result["albums"])
        self.assertEqual(result["albums"]["google_web"]["photos"], 2)
        self.assertEqual(self.fake.calls, 2)
        self.assertEqual(result["photos"], 2)

    def test_sync_all_reports_web_errors_without_failing_album_list(self):
        self.service.save_web_session(WEB_COOKIES, "UA")
        self.wait_sync()
        self.fake.error = GoogleWebError("Google ha limitado temporalmente las peticiones.")
        result = self.service.sync_all()
        self.assertFalse(result["ok"])
        self.assertIn("google_web", result["errors"])
        self.assertIn("limitado", result["errors"]["google_web"])

    def test_scheduler_considers_web_session(self):
        self.service.save_web_session(WEB_COOKIES, "UA")
        self.wait_sync()
        self.assertFalse(self.service._maybe_periodic_sync())
        old = time.time() - 10_000_000
        self.service.library.set_album_meta("google_web", last_attempt=old, last_sync=old)
        self.assertTrue(self.service._maybe_periodic_sync())
        self.assertTrue(wait_until(lambda: not self.service.state()["sync"]["running"], timeout=5))
        self.assertEqual(self.fake.calls, 2)

    def test_open_web_login_uses_launcher(self):
        opened: list[list[str]] = []
        service, env = make_service(
            FakeSession(),
            web_login_launcher=lambda cmd: opened.append(cmd) or SimpleNamespace(pid=5151),
        )
        try:
            result = service.open_web_login()
            self.assertEqual(result, {"started": True, "already_open": False, "pid": 5151})
            self.assertEqual(len(opened), 1)
            cmd = opened[0]
            self.assertTrue(cmd[1].endswith("frame/weblogin.py"))
            self.assertIn("--backend-url", cmd)
            self.assertIn(service.base_url, cmd)

            def boom(cmd):
                raise OSError("sin pantalla")

            service._web_login_launcher = boom
            with self.assertRaises(ServiceError) as ctx:
                service.open_web_login()
            self.assertEqual(ctx.exception.status, 500)
            self.assertIn("No se pudo abrir la ventana", ctx.exception.message)
        finally:
            env.cleanup()

    def test_config_cannot_activate_web_directly(self):
        with self.assertRaises(ServiceError) as ctx:
            self.service.update_config({"web": {"connected": True}})
        self.assertEqual(ctx.exception.status, 400)


class WebImageCacheTests(unittest.TestCase):
    def test_web_photos_use_cookie_and_size_suffix(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = FakeSession()
            session.add(
                "GET",
                "usercontent",
                FakeResponse(200, content=image_bytes(800, 600), headers={"Content-Type": "image/jpeg"}),
            )
            cache = ImageCache(Path(tmp) / "cache", Path(tmp) / "picker", session=session)
            cache.set_web_cookie_header("SID=abc; SAPISID=def")
            photo = {
                "id": "gw_1",
                "provider": "google_web",
                "base_url": "https://photos.fife.usercontent.google.com/pw/ABC",
            }
            path, media = cache.get(photo, 640)
            self.assertEqual(media, "image/jpeg")
            self.assertTrue(path.is_file())
            method, url, kwargs = session.calls[0]
            self.assertEqual(url, "https://photos.fife.usercontent.google.com/pw/ABC=w640-h640-k-no")
            self.assertEqual(kwargs["headers"]["Cookie"], "SID=abc; SAPISID=def")
            self.assertEqual(kwargs["headers"]["Referer"], "https://photos.google.com/")

            # Una foto de álbum compartido no lleva cookies ni -k-no.
            shared = {
                "id": "sh_1",
                "provider": "shared",
                "base_url": "https://lh3.googleusercontent.com/pw/XYZ",
            }
            cache.get(shared, 640)
            _method, url, kwargs = session.calls[1]
            self.assertEqual(url, "https://lh3.googleusercontent.com/pw/XYZ=w640-h640")
            self.assertNotIn("headers", kwargs)
            cache.set_web_cookie_header(None)
            self.assertIsNone(cache._web_cookie_header)


# ---------------------------------------------------------------------------
# Endpoints HTTP
# ---------------------------------------------------------------------------

from tests.test_server import ServerTestBase  # noqa: E402


class WebEndpointTests(ServerTestBase):
    def setUp(self):
        super().setUp()
        self.web_fake = FakeWebClient(photos=[WebPhoto("http-1", "https://lh3.googleusercontent.com/pw/U", 800, 600, None)])
        self.web_login_cmds: list[list[str]] = []
        self.service._make_web_client = lambda: self.web_fake
        self.service._web_login_launcher = (
            lambda cmd: self.web_login_cmds.append(cmd) or SimpleNamespace(pid=6060)
        )

    def wait_web_sync(self):
        self.assertTrue(wait_until(lambda: not self.service.web_overview()["syncing"], timeout=5))

    def test_web_status_initial(self):
        status, data, _ = self.request("GET", "/api/web/status")
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertFalse(data["connected"])
        self.assertEqual(data["photo_count"], 0)
        self.assertEqual(data["progress"], {"found": 0, "pages": 0})

    def test_web_login_endpoint(self):
        status, data, _ = self.request("POST", "/api/web/login", {})
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "started": True, "already_open": False, "pid": 6060})
        self.assertEqual(len(self.web_login_cmds), 1)
        status, data, _ = self.request("GET", "/api/web/login")
        self.assertEqual(status, 405)

    def test_web_session_validation(self):
        status, data, _ = self.request("POST", "/api/web/session", {})
        self.assertEqual(status, 400)
        self.assertIn("cookies", data["error"].lower())
        status, data, _ = self.request("POST", "/api/web/session", {"cookies": [{"name": "NID", "value": "x"}]})
        self.assertEqual(status, 400)
        self.assertIn("sesión", data["error"].lower())
        status, data, _ = self.request("POST", "/api/web/session", {"cookies": WEB_COOKIES, "user_agent": 5})
        self.assertEqual(status, 400)
        self.assertFalse(self.service.web_overview()["connected"])

    def test_web_session_sync_and_disconnect_endpoints(self):
        status, data, _ = self.request("POST", "/api/web/session", {"cookies": WEB_COOKIES, "user_agent": "UA"})
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(data["connected"])
        self.wait_web_sync()
        status, data, _ = self.request("GET", "/api/web/status")
        self.assertEqual(status, 200)
        self.assertEqual(data["photo_count"], 1)
        self.assertFalse(data["syncing"])
        status, data, _ = self.request("GET", "/api/state")
        self.assertEqual(data["web_photos"], 1)
        self.assertTrue(data["web"]["connected"])
        status, slideshow, _ = self.request("GET", "/api/slideshow")
        self.assertEqual(slideshow["total"], 1)
        self.assertEqual(slideshow["photos"][0]["provider"], "google_web")
        status, data, _ = self.request("POST", "/api/web/sync", {})
        self.assertEqual(status, 202)
        self.assertTrue(data["started"])
        self.wait_web_sync()
        self.assertEqual(self.web_fake.calls, 2)
        status, data, _ = self.request("POST", "/api/web/disconnect", {})
        self.assertEqual(status, 200)
        self.assertTrue(data["disconnected"])
        self.assertEqual(data["photos_removed"], 1)
        status, data, _ = self.request("GET", "/api/web/status")
        self.assertFalse(data["connected"])
        self.assertEqual(data["photo_count"], 0)
        status, data, _ = self.request("POST", "/api/web/sync", {})
        self.assertEqual(status, 400)

    def test_web_sync_requires_session(self):
        status, data, _ = self.request("POST", "/api/web/sync", {})
        self.assertEqual(status, 400)
        self.assertIn("sesión", data["error"].lower())

    def test_web_cookies_are_never_returned_by_status(self):
        self.request("POST", "/api/web/session", {"cookies": WEB_COOKIES, "user_agent": "UA"})
        self.wait_web_sync()
        status, data, _ = self.request("GET", "/api/web/status")
        raw = json.dumps(data)
        self.assertNotIn("sid-value", raw)
        self.assertNotIn("sap-value", raw)
        self.assertNotIn("cookies", data)


if __name__ == "__main__":
    unittest.main()
