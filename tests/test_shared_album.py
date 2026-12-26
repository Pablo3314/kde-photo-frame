import json
import unittest

import requests

from backend.providers import shared_album as sa
from tests.helpers import (
    ALBUM_KEY,
    AUTH_KEY,
    SHARE_URL,
    FakeResponse,
    FakeSession,
    album_html,
    album_item,
    album_session,
    batch_response,
)


class NormalizeUrlTests(unittest.TestCase):
    def test_short_link(self):
        self.assertEqual(sa.normalize_album_url("https://photos.app.goo.gl/umEvcQBtYcDGBzR16"), "https://photos.app.goo.gl/umEvcQBtYcDGBzR16")
        self.assertEqual(sa.normalize_album_url("  photos.app.goo.gl/AbCd1234/  "), "https://photos.app.goo.gl/AbCd1234")

    def test_long_link(self):
        url = "https://photos.google.com/share/ABC_def-123?key=XYZ_987-abc"
        self.assertEqual(sa.normalize_album_url(url), url)
        self.assertEqual(
            sa.normalize_album_url("https://www.photos.google.com/share/ABC_def-123?key=XYZ_987-abc&hl=es"),
            "https://photos.google.com/share/ABC_def-123?key=XYZ_987-abc",
        )

    def test_invalid_links(self):
        bad = [
            "",
            "   ",
            None,
            "ftp://photos.app.goo.gl/abcd",
            "https://photos.app.goo.gl/a",
            "https://photos.google.com/share/abc",  # sin key
            "https://photos.google.com/album/abc?key=xyz",
            "https://example.com/share/abc?key=xyz",
            "https://photos.google.com/u/0/",
        ]
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(sa.SharedAlbumError):
                    sa.normalize_album_url(url)  # type: ignore[arg-type]


class ParsingTests(unittest.TestCase):
    def test_parse_item_cleans_url_and_keeps_metadata(self):
        photo = sa._parse_album_item(album_item("id1", width=4000, height=3000, ts=1_650_000_000_000))
        self.assertEqual(photo.raw_id, "id1")
        self.assertEqual(photo.base_url, "https://lh3.googleusercontent.com/pw/PHOTO")
        self.assertEqual((photo.width, photo.height), (4000, 3000))
        self.assertEqual(photo.captured_ms, 1_650_000_000_000)

    def test_video_items_are_skipped(self):
        self.assertIsNone(sa._parse_album_item(album_item("vid", video=True)))

    def test_live_photo_without_video_duration_is_kept(self):
        raw = album_item("live1")
        raw.append({"999999": ["metadato extra"]})
        raw.append([["extra"]])
        photo = sa._parse_album_item(raw)
        self.assertIsNotNone(photo)
        self.assertEqual(photo.raw_id, "live1")

    def test_malformed_items_are_ignored(self):
        bad = [None, "texto", [], ["id"], ["id", ["no-http", 1, 2]], ["", ["https://x", 1, 2]], ["id", ["https://x"]]]
        for raw in bad:
            with self.subTest(raw=raw):
                self.assertIsNone(sa._parse_album_item(raw))

    def test_non_positive_dimensions_and_bad_timestamps_become_none(self):
        photo = sa._parse_album_item(["id", ["https://lh3.googleusercontent.com/pw/A=w100-h100", 0, -5], 10**14, None])
        self.assertIsNone(photo.width)
        self.assertIsNone(photo.height)
        self.assertIsNone(photo.captured_ms)

    def test_url_size_suffixes(self):
        for suffix in ("=w1920-h1080", "=w800-h600-k-no", "=h500-w400-p", "=w0-h0"):
            with self.subTest(suffix=suffix):
                self.assertEqual(sa._strip_size_suffix("https://lh3.googleusercontent.com/pw/A" + suffix), "https://lh3.googleusercontent.com/pw/A")
        untouched = "https://lh3.googleusercontent.com/pw/A"
        self.assertEqual(sa._strip_size_suffix(untouched), untouched)

    def test_titles_are_cleaned(self):
        html = album_html([], title="Scuba faves", og_title="Scuba faves · 1 ene 2020 – 2 feb 2023 📸")
        title, og = sa._extract_titles(html)
        self.assertEqual(title, "Scuba faves")
        self.assertEqual(og, "Scuba faves")
        html = '<html><head><title>Fotos - Google Photos</title><meta property="og:title" content="Shared album"></head></html>'
        title, og = sa._extract_titles(html)
        self.assertEqual(title, "Fotos")
        self.assertEqual(og, "")

    def test_extract_keys_from_html(self):
        keys = sa._extract_keys_from_html(album_html([]))
        self.assertEqual((keys.album_key, keys.auth_key), (ALBUM_KEY, AUTH_KEY))
        self.assertIsNone(sa._extract_keys_from_html("<html></html>"))

    def test_keys_from_url(self):
        keys = sa._keys_from_url(SHARE_URL)
        self.assertEqual((keys.album_key, keys.auth_key), (ALBUM_KEY, AUTH_KEY))
        self.assertIsNone(sa._keys_from_url("https://photos.google.com/share/abc"))
        self.assertIsNone(sa._keys_from_url("https://photos.app.goo.gl/abcd"))

    def test_parse_album_html(self):
        items = [album_item("a"), album_item("b"), album_item("video", video=True), album_item("a")]
        photos = sa.parse_album_html(album_html(items))
        self.assertEqual([p.raw_id for p in photos], ["a", "b"])
        self.assertEqual(sa.parse_album_html("<html>sin datos</html>"), [])
        # JSON inválido en el bloque: se ignora sin lanzar
        broken = "<script>AF_initDataCallback({key:'ds:1', data:[[[\"x\"],]});</script>"
        self.assertEqual(sa.parse_album_html(broken), [])

    def test_parse_batch_response(self):
        raw_items = [album_item("a"), album_item("b")]
        resp = batch_response(raw_items, "NEXT", title="Verano", dates=[1, 10**15], cover="https://lh3.googleusercontent.com/pw/C=w800")
        items, token, meta = sa._parse_batch_response(resp.text)
        self.assertEqual(len(items), 2)
        self.assertEqual(token, "NEXT")
        parsed_meta = sa._album_meta_from_batch(meta)
        self.assertEqual(parsed_meta["title"], "Verano")
        self.assertEqual(parsed_meta["start_ms"], 1)
        self.assertEqual(parsed_meta["start_ms"], 1)
        self.assertIsNone(parsed_meta.get("end_ms"))  # 10**15 no es un timestamp plausible
        self.assertEqual(parsed_meta["cover_url"], "https://lh3.googleusercontent.com/pw/C")

    def test_parse_batch_response_errors(self):
        for body in ("", ")]}'\n", '["sin nada"]', "[['wrb.fr','otro','{}']]", "[['wrb.fr','snAcKc','no-json']]"):
            with self.subTest(body=body):
                with self.assertRaises(sa.SharedAlbumError):
                    sa._parse_batch_response(body)

    def test_meta_from_batch_with_garbage(self):
        self.assertEqual(sa._album_meta_from_batch(None), {})
        self.assertEqual(sa._album_meta_from_batch(["x"]), {})
        meta = sa._album_meta_from_batch([None, "  Título  ", [1_600_000_000_000, 1_700_000_000_000], None, ["ftp://no-http"]])
        self.assertEqual(meta["title"], "Título")
        self.assertEqual(meta["start_ms"], 1_600_000_000_000)
        self.assertEqual(meta["end_ms"], 1_700_000_000_000)
        self.assertNotIn("cover_url", meta)


class FetchAlbumTests(unittest.TestCase):
    def test_paginates_until_no_token(self):
        pages = [
            [album_item("a"), album_item("b"), album_item("vid", video=True)],
            [album_item("c"), album_item("b")],
        ]
        session = album_session(pages, tokens=["tok-2", None])
        sleeps: list[float] = []
        result = sa.fetch_album("https://photos.app.goo.gl/AbCd1234", session=session, pace=0.4, sleep=sleeps.append)
        self.assertEqual([p.raw_id for p in result.items], ["a", "b", "c"])
        self.assertEqual(result.pages, 2)
        self.assertTrue(result.complete)
        self.assertIsNone(result.warning)
        self.assertEqual(result.album_key, ALBUM_KEY)
        self.assertEqual(result.title, "Vacaciones")
        self.assertEqual(result.start_ms, 1_600_000_000_000)
        self.assertEqual(result.end_ms, 1_700_000_000_000)
        self.assertEqual(result.cover_url, "https://lh3.googleusercontent.com/pw/COVER")
        self.assertEqual(sleeps, [0.4])
        self.assertEqual(session.count("POST", "batchexecute"), 2)
        # el cuerpo de la petición incluye la clave del álbum y el token
        first_body = session.calls[-2][2]["data"]
        second_body = session.calls[-1][2]["data"]
        self.assertIn(ALBUM_KEY, first_body)
        self.assertIn("tok-2", second_body)
        self.assertNotIn("tok-2", first_body)

    def test_partial_result_when_second_page_fails(self):
        session = FakeSession()
        session.add("GET", "photos.", FakeResponse(200, text=album_html([album_item("a")]), url=SHARE_URL, headers={"Content-Type": "text/html"}))
        session.add("POST", "batchexecute", [
            batch_response([album_item("a")], "tok-2"),
            requests.ConnectionError("sin red"),
        ])
        result = sa.fetch_album(SHARE_URL, session=session, pace=0, sleep=lambda _: None)
        self.assertEqual([p.raw_id for p in result.items], ["a"])
        self.assertFalse(result.complete)
        self.assertIn("página 2", result.warning)
        self.assertEqual(result.pages, 1)

    def test_fallback_to_embedded_html_when_batch_fails(self):
        items = [album_item("a"), album_item("b")]
        session = FakeSession()
        session.add("GET", "photos.", FakeResponse(200, text=album_html(items), url=SHARE_URL, headers={"Content-Type": "text/html"}))
        session.add("POST", "batchexecute", FakeResponse(500, text="error"))
        result = sa.fetch_album(SHARE_URL, session=session, pace=0, sleep=lambda _: None)
        self.assertEqual([p.raw_id for p in result.items], ["a", "b"])
        self.assertTrue(result.complete)  # menos de PAGE_SIZE fotos: el HTML está completo
        self.assertTrue(result.warning)
        self.assertGreaterEqual(result.pages, 1)

    def test_max_items_limit(self):
        pages = [[album_item("a"), album_item("b"), album_item("c")], [album_item("d")]]
        session = album_session(pages, tokens=["tok-2", None])
        result = sa.fetch_album(SHARE_URL, session=session, max_items=2, pace=0, sleep=lambda _: None)
        self.assertFalse(result.complete)
        self.assertIn("límite de 2", result.warning)

    def test_repeated_token_stops(self):
        session = album_session(
            [[album_item("a")], [album_item("b")], [album_item("c")]],
            tokens=["tok-2", "tok-2", None],
        )
        result = sa.fetch_album(SHARE_URL, session=session, pace=0, sleep=lambda _: None)
        self.assertEqual([p.raw_id for p in result.items], ["a", "b"])
        self.assertFalse(result.complete)
        self.assertIn("repetida", result.warning)

    def test_page_without_new_items_stops(self):
        session = album_session(
            [[album_item("a")], [album_item("a")]],
            tokens=["tok-2", None],
        )
        result = sa.fetch_album(SHARE_URL, session=session, pace=0, sleep=lambda _: None)
        self.assertEqual([p.raw_id for p in result.items], ["a"])
        # La última página no aportó fotos nuevas, pero se llegó al final del álbum.
        self.assertTrue(result.complete)

    def test_max_pages_limit(self):
        pages = [[album_item(f"p{i}")] for i in range(4)]
        session = album_session(pages, tokens=["t1", "t2", "t3", None])
        result = sa.fetch_album(SHARE_URL, session=session, max_pages=2, pace=0, sleep=lambda _: None)
        self.assertEqual([p.raw_id for p in result.items], ["p0", "p1"])
        self.assertFalse(result.complete)
        self.assertIn("límite de 2", result.warning)

    def test_missing_album_keys_error(self):
        session = FakeSession()
        session.add("GET", "photos.", FakeResponse(200, text=album_html([], include_keys=False), url="https://photos.google.com/share/desconocido", headers={"Content-Type": "text/html"}))
        with self.assertRaises(sa.SharedAlbumError) as ctx:
            sa.fetch_album("https://photos.app.goo.gl/AbCd1234", session=session, sleep=lambda _: None)
        self.assertIn("público", str(ctx.exception))

    def test_not_html_response_error(self):
        session = FakeSession()
        session.add("GET", "photos.", FakeResponse(200, json_data={"error": "no"}), )
        with self.assertRaises(sa.SharedAlbumError):
            sa.fetch_album("https://photos.app.goo.gl/AbCd1234", session=session, sleep=lambda _: None)

    def test_network_error_opening_album(self):
        session = FakeSession()
        session.add("GET", "photos.", requests.Timeout("lento"))
        with self.assertRaises(sa.SharedAlbumError) as ctx:
            sa.fetch_album("https://photos.app.goo.gl/AbCd1234", session=session, sleep=lambda _: None)
        self.assertIn("No se pudo abrir", str(ctx.exception))

    def test_http_error_opening_album(self):
        session = FakeSession()
        session.add("GET", "photos.", FakeResponse(404, text="no"))
        with self.assertRaises(sa.SharedAlbumError):
            sa.fetch_album("https://photos.app.goo.gl/AbCd1234", session=session, sleep=lambda _: None)

    def test_album_without_photos_raises(self):
        session = FakeSession()
        session.add("GET", "photos.", FakeResponse(200, text=album_html([], include_keys=True), url=SHARE_URL, headers={"Content-Type": "text/html"}))
        session.add("POST", "batchexecute", batch_response([], None))
        with self.assertRaises(sa.SharedAlbumError):
            sa.fetch_album(SHARE_URL, session=session, sleep=lambda _: None)

    def test_invalid_url_raises_before_network(self):
        session = FakeSession()
        with self.assertRaises(sa.SharedAlbumError):
            sa.fetch_album("https://example.com/x", session=session)
        self.assertEqual(session.calls, [])

    def test_keys_from_final_redirect_url_when_html_has_none(self):
        session = FakeSession()
        html = album_html([album_item("a")], include_keys=False)
        session.add("GET", "photos.", FakeResponse(200, text=html, url=SHARE_URL, headers={"Content-Type": "text/html"}))
        session.add("POST", "batchexecute", batch_response([album_item("a")], None))

        class _RedirectSession(FakeSession):
            pass

        result = sa.fetch_album("https://photos.app.goo.gl/AbCd1234", session=session, pace=0, sleep=lambda _: None)
        self.assertEqual([p.raw_id for p in result.items], ["a"])
        self.assertTrue(result.complete)


if __name__ == "__main__":
    unittest.main()
