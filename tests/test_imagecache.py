import os
import tempfile
import unittest
from pathlib import Path

from backend.imagecache import ImageCache, ImageError
from tests.helpers import FakeResponse, FakeSession, image_bytes, image_size, solid_png


class ImageCacheLocalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cache_dir = self.root / "cache"
        self.library_dir = self.root / "picker"
        self.cache = ImageCache(self.cache_dir, self.library_dir)

    def tearDown(self):
        self._tmp.cleanup()

    def test_local_photo_is_resized_and_converted_to_jpeg(self):
        solid_png(self.library_dir / "pk_1.png", 1600, 1000)
        path, media = self.cache.get({"id": "pk_1", "local_file": "pk_1.png"}, 640)
        self.assertEqual(media, "image/jpeg")
        self.assertEqual(path.suffix, ".jpg")
        self.assertEqual(image_size(path), (640, 400))
        self.assertTrue(path.is_file())

    def test_never_upscales(self):
        solid_png(self.library_dir / "pk_2.png", 300, 200)
        path, _ = self.cache.get({"id": "pk_2", "local_file": "pk_2.png"}, 1920)
        self.assertEqual(image_size(path), (300, 200))

    def test_different_widths_produce_different_files(self):
        solid_png(self.library_dir / "pk_1.png", 1600, 1000)
        a, _ = self.cache.get({"id": "pk_1", "local_file": "pk_1.png"}, 480)
        b, _ = self.cache.get({"id": "pk_1", "local_file": "pk_1.png"}, 960)
        self.assertNotEqual(a, b)
        self.assertEqual(image_size(a), (480, 300))
        self.assertEqual(image_size(b), (960, 600))

    def test_cache_hit_does_not_reencode(self):
        solid_png(self.library_dir / "pk_1.png", 1600, 1000)
        photo = {"id": "pk_1", "local_file": "pk_1.png"}
        first, _ = self.cache.get(photo, 640)
        mtime = first.stat().st_mtime_ns
        os.utime(first, (1000, 1000))
        second, _ = self.cache.get(photo, 640)
        self.assertEqual(first, second)
        self.assertGreater(second.stat().st_mtime, 900_000_000)  # se tocó para el LRU
        self.assertNotEqual(second.stat().st_mtime_ns, mtime)

    def test_missing_local_file_raises(self):
        with self.assertRaises(ImageError):
            self.cache.get({"id": "pk_x", "local_file": "no_existe.png"}, 640)

    def test_corrupt_local_file_raises(self):
        (self.library_dir / "pk_bad.jpg").write_bytes(b"esto no es una imagen")
        with self.assertRaises(ImageError):
            self.cache.get({"id": "pk_bad", "local_file": "pk_bad.jpg"}, 640)

    def test_photo_without_source_raises(self):
        with self.assertRaises(ImageError):
            self.cache.get({"id": "vacio"}, 640)

    def test_missing_id_raises(self):
        with self.assertRaises(ImageError):
            self.cache.get({"local_file": "x.png"}, 640)

    def test_rgba_png_with_transparency_becomes_rgb_jpeg(self):
        from PIL import Image

        img = Image.new("RGBA", (800, 600), (255, 0, 0, 128))
        img.save(self.library_dir / "pk_alpha.png")
        path, media = self.cache.get({"id": "pk_alpha", "local_file": "pk_alpha.png"}, 400)
        self.assertEqual(media, "image/jpeg")
        with Image.open(path) as out:
            self.assertEqual(out.mode, "RGB")
            self.assertEqual(out.size, (400, 300))

    def test_exif_orientation_is_applied(self):
        from PIL import Image

        img = Image.new("RGB", (800, 400), (10, 200, 30))
        exif = img.getexif()
        exif[0x0112] = 6  # rotar 90°
        img.save(self.library_dir / "pk_rot.jpg", exif=exif)
        path, _ = self.cache.get({"id": "pk_rot", "local_file": "pk_rot.jpg"}, 800)
        self.assertEqual(image_size(path), (400, 800))


class ImageCacheRemoteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.session = FakeSession()
        self.refresh_calls = []
        self.cache = ImageCache(
            self.root / "cache",
            self.root / "picker",
            max_mb=64,
            session=self.session,
            on_remote_error=self._on_remote_error,
            timeout=(1.0, 2.0),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def _on_remote_error(self, photo):
        self.refresh_calls.append(dict(photo))
        return {"id": photo["id"], "base_url": "https://lh3.googleusercontent.com/pw/NUEVA"}

    def test_remote_photo_is_downloaded_with_size_suffix(self):
        self.session.add(
            "GET",
            "lh3.googleusercontent.com",
            FakeResponse(200, content=image_bytes(2000, 1200), headers={"Content-Type": "image/jpeg"}),
        )
        photo = {"id": "sh_1", "base_url": "https://lh3.googleusercontent.com/pw/ABC"}
        path, media = self.cache.get(photo, 800)
        self.assertEqual(media, "image/jpeg")
        self.assertEqual(image_size(path), (800, 480))
        method, url, kwargs = self.session.calls[0]
        self.assertEqual((method, url), ("GET", "https://lh3.googleusercontent.com/pw/ABC=w800-h800"))
        self.assertEqual(kwargs["timeout"], (1.0, 2.0))
        # segunda vez: caché, sin nueva descarga
        again, _ = self.cache.get(photo, 800)
        self.assertEqual(again, path)
        self.assertEqual(self.session.count("GET"), 1)

    def test_expired_url_triggers_resync_and_retry(self):
        self.session.add("GET", "lh3.googleusercontent.com/pw/VIEJA", FakeResponse(403, text="caducada"))
        self.session.add(
            "GET",
            "lh3.googleusercontent.com/pw/NUEVA",
            FakeResponse(200, content=image_bytes(1200, 900), headers={"Content-Type": "image/jpeg"}),
        )
        photo = {"id": "sh_2", "base_url": "https://lh3.googleusercontent.com/pw/VIEJA"}
        path, _ = self.cache.get(photo, 640)
        self.assertTrue(path.is_file())
        self.assertEqual(len(self.refresh_calls), 1)
        self.assertEqual([c[1] for c in self.session.calls], [
            "https://lh3.googleusercontent.com/pw/VIEJA=w640-h640",
            "https://lh3.googleusercontent.com/pw/NUEVA=w640-h640",
        ])

    def test_remote_error_without_new_url_raises(self):
        self.session.add("GET", "lh3.googleusercontent.com", FakeResponse(500, text="error"))
        self.cache._on_remote_error = lambda photo: {"id": photo["id"], "base_url": photo["base_url"]}
        with self.assertRaises(ImageError) as ctx:
            self.cache.get({"id": "sh_3", "base_url": "https://lh3.googleusercontent.com/pw/X"}, 640)
        self.assertIn("HTTP 500", str(ctx.exception))

    def test_remote_network_exception_raises_image_error(self):
        import requests

        self.session.add("GET", "lh3.googleusercontent.com", requests.ConnectionError("sin red"))
        self.cache._on_remote_error = None
        with self.assertRaises(ImageError) as ctx:
            self.cache.get({"id": "sh_4", "base_url": "https://lh3.googleusercontent.com/pw/X"}, 640)
        self.assertIn("sin red", str(ctx.exception))

    def test_non_image_content_type_is_rejected(self):
        self.session.add("GET", "lh3.googleusercontent.com", FakeResponse(200, text="<html>login</html>", headers={"Content-Type": "text/html"}))
        self.cache._on_remote_error = None
        with self.assertRaises(ImageError) as ctx:
            self.cache.get({"id": "sh_5", "base_url": "https://lh3.googleusercontent.com/pw/X"}, 640)
        self.assertIn("text/html", str(ctx.exception))

    def test_invalid_remote_url_raises(self):
        self.cache._on_remote_error = None
        with self.assertRaises(ImageError):
            self.cache.get({"id": "sh_6", "base_url": "http://no-https.example/x"}, 640)

    def test_undecodable_format_falls_back_to_raw_bytes(self):
        raw_data = b"HEIC-RAW-BYTES" * 10
        self.session.add("GET", "lh3.googleusercontent.com", FakeResponse(200, content=raw_data, headers={"Content-Type": "image/heic"}))
        photo = {"id": "sh_7", "base_url": "https://lh3.googleusercontent.com/pw/HEIC"}
        path, media = self.cache.get(photo, 640)
        self.assertEqual(media, "image/heic")
        self.assertEqual(path.suffix, ".raw")
        self.assertEqual(path.read_bytes(), raw_data)
        # la siguiente petición sale de la caché (raw + meta)
        again, media2 = self.cache.get(photo, 640)
        self.assertEqual((again, media2), (path, "image/heic"))
        self.assertEqual(self.session.count("GET"), 1)

    def test_undecodable_non_image_raises(self):
        self.session.add("GET", "lh3.googleusercontent.com", FakeResponse(200, content=b"basura", headers={"Content-Type": "application/octet-stream"}))
        self.cache._on_remote_error = None
        with self.assertRaises(ImageError):
            self.cache.get({"id": "sh_8", "base_url": "https://lh3.googleusercontent.com/pw/BIN"}, 640)
        self.assertEqual(list((self.root / "cache").glob("*.raw")), [])


class ImageCacheLruTests(unittest.TestCase):
    def test_evicts_least_recently_used_until_under_target(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        cache = ImageCache(root / "cache", root / "picker")
        for i in range(4):
            solid_png(root / "picker" / f"pk_{i}.png", 900, 900, color=(i * 40, 50, 50))
        paths = []
        for i in range(4):
            paths.append(cache.get({"id": f"pk_{i}", "local_file": f"pk_{i}.png"}, 600)[0])
        # acceso reciente a la primera para que la víctima sea la segunda
        os.utime(paths[0], (2_000_000_000, 2_000_000_000))
        for i, p in enumerate(paths):
            os.utime(p, (1_000_000_000 + i, 1_000_000_000 + i))
        os.utime(paths[0], (2_000_000_000, 2_000_000_000))
        cache.max_bytes = int(sum(p.stat().st_size for p in paths) * 0.9)
        cache._size = None
        extra, _ = cache.get({"id": "pk_extra", "local_file": "pk_0.png"}, 600)
        self.assertTrue(extra.is_file())
        self.assertTrue(paths[0].is_file())  # protegida / usada recientemente
        self.assertFalse(paths[1].is_file())
        total = sum(p.stat().st_size for p in (root / "cache").iterdir() if p.is_file())
        self.assertLessEqual(total, cache.max_bytes)


if __name__ == "__main__":
    unittest.main()
