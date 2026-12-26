import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from backend.providers import picker as pk
from tests.helpers import FakeResponse, FakeSession, image_bytes


def token_response(access="AT-1", refresh="RT-1", expires_in=3600):
    return FakeResponse(200, json_data={
        "access_token": access, "refresh_token": refresh, "expires_in": expires_in, "token_type": "Bearer",
    })


class HelperTests(unittest.TestCase):
    def test_parse_duration(self):
        self.assertEqual(pk.parse_duration("5s"), 5.0)
        self.assertEqual(pk.parse_duration("3.5s"), 3.5)
        self.assertEqual(pk.parse_duration(" 12s "), 12.0)
        self.assertEqual(pk.parse_duration(7), 7.0)
        self.assertEqual(pk.parse_duration("abc", default=9.0), 9.0)
        self.assertEqual(pk.parse_duration(None, default=4.0), 4.0)

    def test_parse_rfc3339(self):
        self.assertEqual(pk.parse_rfc3339("1970-01-01T00:00:10Z"), 10.0)
        self.assertEqual(pk.parse_rfc3339("1970-01-01T01:00:10+01:00"), 10.0)
        self.assertIsNone(pk.parse_rfc3339(""))
        self.assertIsNone(pk.parse_rfc3339(None))
        self.assertIsNone(pk.parse_rfc3339("no es fecha"))

    def test_picker_photo_id_is_stable_and_safe(self):
        pid = pk.picker_photo_id("APhoto/Id+con caracteres raros")
        self.assertTrue(pid.startswith("pk_"))
        self.assertEqual(len(pid), 27)
        self.assertEqual(pid, pk.picker_photo_id("APhoto/Id+con caracteres raros"))
        self.assertNotEqual(pid, pk.picker_photo_id("otro"))
        self.assertRegex(pid, r"^pk_[0-9a-f]{24}$")

    def test_extension_for_mime(self):
        self.assertEqual(pk.extension_for_mime("image/jpeg"), "jpg")
        self.assertEqual(pk.extension_for_mime("image/jpg"), "jpg")
        self.assertEqual(pk.extension_for_mime("image/PNG; charset=x"), "png")
        self.assertEqual(pk.extension_for_mime("image/webp"), "webp")
        self.assertEqual(pk.extension_for_mime("image/heic"), "heic")
        self.assertEqual(pk.extension_for_mime("application/octet-stream"), "img")
        self.assertEqual(pk.extension_for_mime(""), "img")


class PickerClientTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.creds_path = self.root / "credentials.json"
        self.now = [10_000.0]
        self.session = FakeSession()
        self.opened = []

    def tearDown(self):
        self._tmp.cleanup()

    def make(self, client_id="cid.apps.googleusercontent.com", client_secret="s3cr3t", session=None):
        return pk.PickerClient(
            client_id,
            client_secret,
            self.creds_path,
            redirect_uri="http://127.0.0.1:8765/oauth/callback",
            session=session or self.session,
            clock=lambda: self.now[0],
            opener=self.opened.append,
        )

    def connected_client(self, **token_kwargs):
        """Cliente con credenciales ya guardadas mediante exchange_code."""
        self.session.add("POST", pk.TOKEN_ENDPOINT, token_response(**token_kwargs))
        client = self.make()
        client.exchange_code("codigo")
        self.session.calls.clear()
        self.session.routes = [r for r in self.session.routes if "oauth2.googleapis.com" not in str(r[1])]
        return client

    # ------------------------------------------------------------- estado
    def test_initial_status(self):
        client = self.make()
        self.assertTrue(client.has_client)
        self.assertFalse(client.connected)
        self.assertEqual(client.status(), {"has_client": True, "connected": False})
        empty = pk.PickerClient("", "", self.creds_path, session=self.session)
        self.assertFalse(empty.has_client)

    def test_build_auth_url(self):
        client = self.make()
        url = client.build_auth_url("estado-123")
        parts = urlsplit(url)
        self.assertEqual(parts.scheme + "://" + parts.netloc + parts.path, pk.AUTHORIZE_ENDPOINT)
        q = parse_qs(parts.query)
        self.assertEqual(q["client_id"], ["cid.apps.googleusercontent.com"])
        self.assertEqual(q["redirect_uri"], ["http://127.0.0.1:8765/oauth/callback"])
        self.assertEqual(q["response_type"], ["code"])
        self.assertEqual(q["scope"], [pk.SCOPE])
        self.assertEqual(q["access_type"], ["offline"])
        self.assertEqual(q["prompt"], ["consent"])
        self.assertEqual(q["state"], ["estado-123"])
        with self.assertRaises(pk.PickerAuthError):
            pk.PickerClient("", "", self.creds_path).build_auth_url("x")

    def test_open_auth_page_calls_opener_and_survives_errors(self):
        client = self.make()
        url = client.open_auth_page("s")
        self.assertEqual(self.opened, [url])
        client._open = lambda u: (_ for _ in ()).throw(RuntimeError("sin navegador"))
        self.assertEqual(client.open_auth_page("s2"), client.build_auth_url("s2"))

    # -------------------------------------------------------- exchange/refresh
    def test_access_token_requires_connection(self):
        with self.assertRaises(pk.PickerAuthError):
            self.make().access_token()

    def test_exchange_code_saves_credentials(self):
        self.session.add("POST", pk.TOKEN_ENDPOINT, token_response(access="AT-X", refresh="RT-X", expires_in=3600))
        client = self.make()
        creds = client.exchange_code("el-codigo")
        self.assertTrue(client.connected)
        self.assertEqual(client.creds["access_token"], "AT-X")
        self.assertEqual(client.creds["refresh_token"], "RT-X")
        self.assertAlmostEqual(client.creds["expiry"], 10_000.0 + 3600 - 60)
        self.assertTrue(self.creds_path.is_file())
        self.assertEqual(self.creds_path.stat().st_mode & 0o777, 0o600)
        method, url, kwargs = self.session.calls[0]
        self.assertEqual((method, url), ("POST", pk.TOKEN_ENDPOINT))
        self.assertEqual(kwargs["data"]["grant_type"], "authorization_code")
        self.assertEqual(kwargs["data"]["code"], "el-codigo")
        self.assertEqual(kwargs["data"]["redirect_uri"], "http://127.0.0.1:8765/oauth/callback")
        # El token aún es válido: no se pide renovar.
        self.assertEqual(client.access_token(), "AT-X")
        self.assertEqual(self.session.count("POST"), 1)
        # Un cliente nuevo lee las credenciales del disco.
        again = self.make()
        self.assertTrue(again.connected)
        self.assertEqual(again.access_token(), "AT-X")

    def test_exchange_code_without_refresh_token_keeps_previous(self):
        self.session.add("POST", pk.TOKEN_ENDPOINT, token_response(access="AT-1", refresh="RT-1"))
        client = self.make()
        client.exchange_code("uno")
        body = {"access_token": "AT-2", "expires_in": 3600}
        self.session.add("POST", pk.TOKEN_ENDPOINT, FakeResponse(200, json_data=body))
        client.exchange_code("dos")
        self.assertEqual(client.creds["refresh_token"], "RT-1")
        self.assertEqual(client.creds["access_token"], "AT-2")

    def test_exchange_code_errors(self):
        client = self.make()
        # sin access_token
        self.session.add("POST", pk.TOKEN_ENDPOINT, FakeResponse(200, json_data={"refresh_token": "r"}))
        with self.assertRaises(pk.PickerError) as ctx:
            client.exchange_code("c")
        self.assertIn("token de acceso", str(ctx.exception))
        # sin refresh_token (primera vez)
        self.session.add("POST", pk.TOKEN_ENDPOINT, FakeResponse(200, json_data={"access_token": "a"}))
        with self.assertRaises(pk.PickerError) as ctx:
            client.exchange_code("c")
        self.assertIn("refresh token", str(ctx.exception))
        # error de Google con descripción
        self.session.add("POST", pk.TOKEN_ENDPOINT, FakeResponse(400, json_data={"error": "invalid_grant", "error_description": "Bad code"}))
        with self.assertRaises(pk.PickerError) as ctx:
            client.exchange_code("c")
        self.assertIn("Bad code", str(ctx.exception))
        # error sin JSON
        self.session.add("POST", pk.TOKEN_ENDPOINT, FakeResponse(500, text="fallo interno"))
        with self.assertRaises(pk.PickerError) as ctx:
            client.exchange_code("c")
        self.assertIn("fallo interno", str(ctx.exception))
        self.assertFalse(client.connected)

    def test_exchange_code_network_error(self):
        import requests

        self.session.add("POST", pk.TOKEN_ENDPOINT, requests.Timeout("lento"))
        client = self.make()
        with self.assertRaises(pk.PickerError) as ctx:
            client.exchange_code("c")
        self.assertIn("No se pudo contactar con Google", str(ctx.exception))

    def test_exchange_code_requires_client(self):
        with self.assertRaises(pk.PickerAuthError):
            pk.PickerClient("", "", self.creds_path, session=self.session).exchange_code("c")

    def test_refresh_when_expired(self):
        client = self.connected_client(access="AT-1", refresh="RT-1", expires_in=3600)
        self.session.add("POST", pk.TOKEN_ENDPOINT, token_response(access="AT-2", refresh="RT-2", expires_in=3600))
        self.now[0] += 3600  # caducado
        self.assertEqual(client.access_token(), "AT-2")
        method, url, kwargs = self.session.calls[-1]
        self.assertEqual(kwargs["data"]["grant_type"], "refresh_token")
        self.assertEqual(kwargs["data"]["refresh_token"], "RT-1")
        self.assertEqual(client.creds["refresh_token"], "RT-2")
        self.assertEqual(client.creds["access_token"], "AT-2")
        self.assertEqual(self.make().creds["access_token"], "AT-2")

    def test_refresh_keeps_refresh_token_if_not_returned(self):
        client = self.connected_client(access="AT-1", refresh="RT-1", expires_in=3600)
        self.session.add("POST", pk.TOKEN_ENDPOINT, FakeResponse(200, json_data={"access_token": "AT-2", "expires_in": 3600}))
        self.now[0] += 3600
        self.assertEqual(client.access_token(), "AT-2")
        self.assertEqual(client.creds["refresh_token"], "RT-1")

    def test_refresh_rejected_raises_auth_error(self):
        client = self.connected_client(access="AT-1", refresh="RT-1", expires_in=3600)
        self.session.add("POST", pk.TOKEN_ENDPOINT, FakeResponse(400, json_data={"error": "invalid_grant"}))
        self.now[0] += 3600
        with self.assertRaises(pk.PickerAuthError) as ctx:
            client.access_token()
        self.assertIn("caducó", str(ctx.exception))

    def test_refresh_without_new_token(self):
        client = self.connected_client()
        self.session.add("POST", pk.TOKEN_ENDPOINT, FakeResponse(200, json_data={"token_type": "Bearer"}))
        self.now[0] += 3600
        with self.assertRaises(pk.PickerAuthError):
            client.access_token()

    def test_refresh_requires_connection_and_client(self):
        client = self.make()
        with self.assertRaises(pk.PickerAuthError):
            client.refresh_access_token()
        bare = pk.PickerClient("", "", self.creds_path, session=self.session)
        with self.assertRaises(pk.PickerAuthError):
            bare.refresh_access_token()

    def test_disconnect(self):
        client = self.connected_client()
        self.assertTrue(self.creds_path.exists())
        client.disconnect()
        self.assertFalse(client.connected)
        self.assertFalse(self.creds_path.exists())
        client.disconnect()  # idempotente

    # ---------------------------------------------------------- API REST
    def test_create_session(self):
        client = self.connected_client()
        self.session.add("POST", pk.PICKER_API + "/sessions", FakeResponse(200, json_data={
            "id": "sess-1", "pickerUri": "https://photos.google.com/picker/sess-1",
            "pollingConfig": {"pollInterval": "5s", "timeoutIn": "1800s"},
        }))
        session = client.create_session(max_items=5000)
        self.assertEqual(session["id"], "sess-1")
        method, url, kwargs = self.session.calls[-1]
        self.assertEqual((method, url), ("POST", pk.PICKER_API + "/sessions"))
        self.assertEqual(kwargs["json"], {"pickingConfig": {"maxItemCount": "2000"}})  # tope de la API
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer AT-1")

    def test_create_session_validation(self):
        client = self.connected_client()
        self.session.add("POST", pk.PICKER_API + "/sessions", FakeResponse(200, json_data={"id": "solo-id"}))
        with self.assertRaises(pk.PickerError):
            client.create_session()
        self.session.add("POST", pk.PICKER_API + "/sessions", FakeResponse(200, json_data=["no", "dict"]))
        with self.assertRaises(pk.PickerError):
            client.create_session()

    def test_get_and_delete_session(self):
        client = self.connected_client()
        self.session.add("GET", pk.PICKER_API + "/sessions/sess-1", FakeResponse(200, json_data={"id": "sess-1", "mediaItemsSet": True}))
        self.assertTrue(client.get_session("sess-1")["mediaItemsSet"])
        self.session.add("GET", pk.PICKER_API + "/sessions/malo", FakeResponse(200, json_data=["x"]))
        with self.assertRaises(pk.PickerError):
            client.get_session("malo")
        self.session.add("DELETE", pk.PICKER_API + "/sessions/sess-1", FakeResponse(200, text=""))
        client.delete_session("sess-1")
        self.assertEqual(self.session.calls[-1][0], "DELETE")
        # delete_session nunca propaga errores
        self.session.add("DELETE", pk.PICKER_API + "/sessions/sess-2", FakeResponse(500, text="error"))
        client.delete_session("sess-2")
        self.assertEqual(self.session.calls[-1][0], "DELETE")

    def test_list_media_items_paginates(self):
        client = self.connected_client()
        self.session.add("GET", pk.PICKER_API + "/mediaItems", [
            FakeResponse(200, json_data={"mediaItems": [{"id": "a"}, {"id": "b"}], "nextPageToken": "pag-2"}),
            FakeResponse(200, json_data={"mediaItems": [{"id": "c"}]}),
        ])
        items = client.list_media_items("sess-1")
        self.assertEqual([i["id"] for i in items], ["a", "b", "c"])
        calls = [c for c in self.session.calls if c[0] == "GET" and "/mediaItems" in c[1]]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][2]["params"], {"sessionId": "sess-1", "pageSize": 100})
        self.assertEqual(calls[1][2]["params"], {"sessionId": "sess-1", "pageSize": 100, "pageToken": "pag-2"})

    def test_list_media_items_invalid_payload(self):
        client = self.connected_client()
        self.session.add("GET", pk.PICKER_API + "/mediaItems", FakeResponse(200, json_data=["no"]))
        with self.assertRaises(pk.PickerError):
            client.list_media_items("s")

    def test_request_errors(self):
        client = self.connected_client()
        self.session.add("GET", pk.PICKER_API + "/sessions/x", FakeResponse(403, json_data={"error": {"message": "Request had insufficient authentication scopes."}}))
        with self.assertRaises(pk.PickerAuthError):
            client.get_session("x")
        self.session.add("GET", pk.PICKER_API + "/sessions/x", FakeResponse(404, json_data={"error": {"message": "Session not found"}}))
        with self.assertRaises(pk.PickerError) as ctx:
            client.get_session("x")
        self.assertIn("404", str(ctx.exception))
        self.assertIn("Session not found", str(ctx.exception))
        self.session.add("GET", pk.PICKER_API + "/sessions/x", FakeResponse(500, text="fallo"))
        with self.assertRaises(pk.PickerError) as ctx:
            client.get_session("x")
        self.assertIn("fallo", str(ctx.exception))
        self.session.add("GET", pk.PICKER_API + "/sessions/x", FakeResponse(200, text="no json"))
        with self.assertRaises(pk.PickerError):
            client.get_session("x")

    def test_request_network_error(self):
        import requests

        client = self.connected_client()
        self.session.add("GET", pk.PICKER_API + "/sessions/x", requests.ConnectionError("sin red"))
        with self.assertRaises(pk.PickerError) as ctx:
            client.get_session("x")
        self.assertIn("Error de red", str(ctx.exception))

    def test_request_retries_once_after_401(self):
        client = self.connected_client(access="AT-1", refresh="RT-1", expires_in=3600)
        self.session.add("POST", pk.TOKEN_ENDPOINT, token_response(access="AT-2", refresh="RT-1", expires_in=3600))
        self.session.add("GET", pk.PICKER_API + "/sessions/s1", [
            FakeResponse(401, json_data={"error": {"message": "expired"}}),
            FakeResponse(200, json_data={"id": "s1"}),
        ])
        self.assertEqual(client.get_session("s1")["id"], "s1")
        auth_headers = [c[2]["headers"]["Authorization"] for c in self.session.calls if c[1].endswith("/sessions/s1")]
        self.assertEqual(auth_headers, ["Bearer AT-1", "Bearer AT-2"])

    def test_download_media(self):
        client = self.connected_client()
        data = image_bytes(640, 480)
        self.session.add("GET", "https://lh3.googleusercontent.com/pw/FOTO", FakeResponse(
            200, content=data, headers={"Content-Type": "image/webp; charset=binary"},
        ))
        body, mime = client.download_media("https://lh3.googleusercontent.com/pw/FOTO=w100-h100")
        self.assertEqual((body, mime), (data, "image/webp"))
        method, url, kwargs = self.session.calls[-1]
        self.assertEqual(url, "https://lh3.googleusercontent.com/pw/FOTO=w2560-h2560")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer AT-1")

    def test_download_media_errors_and_retry(self):
        client = self.connected_client(access="AT-1", refresh="RT-1", expires_in=3600)
        with self.assertRaises(pk.PickerError):
            client.download_media("http://no-https.example/foto")
        with self.assertRaises(pk.PickerError):
            client.download_media("no-es-url")
        # 401 -> renueva y reintenta
        self.session.add("POST", pk.TOKEN_ENDPOINT, token_response(access="AT-2", refresh="RT-1", expires_in=3600))
        data = image_bytes(100, 100, fmt="PNG")
        self.session.add("GET", "https://lh3.googleusercontent.com/pw/REINTENTO", [
            FakeResponse(401, text="expired"),
            FakeResponse(200, content=data, headers={"Content-Type": "image/png"}),
        ])
        body, mime = client.download_media("https://lh3.googleusercontent.com/pw/REINTENTO")
        self.assertEqual((body, mime), (data, "image/png"))
        # 404
        self.session.add("GET", "https://lh3.googleusercontent.com/pw/NO", FakeResponse(404, text="no"))
        with self.assertRaises(pk.PickerError) as ctx:
            client.download_media("https://lh3.googleusercontent.com/pw/NO")
        self.assertIn("404", str(ctx.exception))
        # vacío
        self.session.add("GET", "https://lh3.googleusercontent.com/pw/VACIO", FakeResponse(200, content=b"", headers={"Content-Type": "image/jpeg"}))
        with self.assertRaises(pk.PickerError):
            client.download_media("https://lh3.googleusercontent.com/pw/VACIO")
        # Content-Type ausente -> image/jpeg por defecto
        self.session.add("GET", "https://lh3.googleusercontent.com/pw/SIN", FakeResponse(200, content=data))
        _, mime2 = client.download_media("https://lh3.googleusercontent.com/pw/SIN")
        self.assertEqual(mime2, "image/jpeg")

    def test_download_media_network_error(self):
        import requests

        client = self.connected_client()
        self.session.add("GET", "https://lh3.googleusercontent.com/pw/X", requests.Timeout("lento"))
        with self.assertRaises(pk.PickerError) as ctx:
            client.download_media("https://lh3.googleusercontent.com/pw/X")
        self.assertIn("No se pudo descargar", str(ctx.exception))

    def test_corrupt_credentials_file_is_ignored(self):
        self.creds_path.write_text("{roto", encoding="utf-8")
        client = self.make()
        self.assertFalse(client.connected)


if __name__ == "__main__":
    unittest.main()
