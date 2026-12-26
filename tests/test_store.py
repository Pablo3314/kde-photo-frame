import tempfile
import unittest
from pathlib import Path

from backend.store import Library


def shared_photo(pid: str, album_id: str = "alb_1", **extra):
    photo = {
        "id": pid,
        "provider": "shared",
        "album_id": album_id,
        "album": "Vacaciones",
        "base_url": f"https://lh3.googleusercontent.com/pw/{pid}",
        "width": 1920,
        "height": 1080,
        "date": 1_700_000_000_000,
    }
    photo.update(extra)
    return photo


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.path = self.root / "library.json"
        self.lib = Library(self.path, self.root / "picker")

    def tearDown(self):
        self._tmp.cleanup()

    def test_empty_library(self):
        self.assertEqual(self.lib.count(), 0)
        self.assertEqual(self.lib.slideshow_photos(), [])
        self.assertEqual(self.lib.revision, 0)
        self.assertEqual(self.lib.album_meta("alb_1"), None)

    def test_replace_album_adds_photos_and_meta(self):
        counts = self.lib.replace_album("alb_1", {"title": "Vacaciones", "last_sync": 100.0}, [shared_photo("sh_a"), shared_photo("sh_b")])
        self.assertEqual(counts, {"added": 2, "updated": 0, "removed": 0})
        self.assertEqual(self.lib.count(), 2)
        self.assertEqual(self.lib.count("shared"), 2)
        self.assertEqual(self.lib.count_album("alb_1"), 2)
        meta = self.lib.album_meta("alb_1")
        self.assertEqual(meta["title"], "Vacaciones")
        self.assertEqual(meta["photo_count"], 2)
        self.assertEqual(self.lib.revision, 1)

    def test_replace_album_removes_missing_when_complete(self):
        self.lib.replace_album("alb_1", {"title": "V"}, [shared_photo("sh_a"), shared_photo("sh_b")])
        self.lib.replace_album("alb_2", {"title": "O"}, [shared_photo("sh_c", "alb_2")])
        counts = self.lib.replace_album("alb_1", {"title": "V"}, [shared_photo("sh_b"), shared_photo("sh_new")])
        self.assertEqual(counts, {"added": 1, "updated": 1, "removed": 1})
        self.assertIsNone(self.lib.get("sh_a"))
        self.assertIsNotNone(self.lib.get("sh_new"))
        self.assertEqual(self.lib.count_album("alb_1"), 2)
        self.assertEqual(self.lib.count_album("alb_2"), 1)

    def test_incomplete_replace_merges_and_keeps_old_photos(self):
        self.lib.replace_album("alb_1", {"title": "V"}, [shared_photo("sh_a"), shared_photo("sh_b")])
        counts = self.lib.replace_album("alb_1", {"title": "V"}, [shared_photo("sh_b", album="Nuevo título")], complete=False)
        self.assertEqual(counts, {"added": 0, "updated": 1, "removed": 0})
        self.assertEqual(self.lib.count_album("alb_1"), 2)
        self.assertEqual(self.lib.get("sh_b")["album"], "Nuevo título")

    def test_replace_preserves_added_at(self):
        self.lib.replace_album("alb_1", {}, [shared_photo("sh_a")])
        first = self.lib.get("sh_a")["added_at"]
        self.lib.replace_album("alb_1", {}, [shared_photo("sh_a")])
        self.assertEqual(self.lib.get("sh_a")["added_at"], first)

    def test_photos_of_other_albums_are_untouched(self):
        self.lib.upsert_picker_photos([{"id": "pk_1", "provider": "picker", "local_file": "pk_1.jpg", "album": "Google Fotos"}])
        self.lib.replace_album("alb_1", {}, [shared_photo("sh_a")])
        self.lib.replace_album("alb_1", {}, [])
        self.assertIsNotNone(self.lib.get("pk_1"))
        self.assertEqual(self.lib.count("picker"), 1)
        self.assertEqual(self.lib.count("shared"), 0)

    def test_remove_album(self):
        self.lib.replace_album("alb_1", {"title": "V"}, [shared_photo("sh_a"), shared_photo("sh_b")])
        self.lib.replace_album("alb_2", {"title": "O"}, [shared_photo("sh_c", "alb_2")])
        self.assertEqual(self.lib.remove_album("alb_1"), 2)
        self.assertIsNone(self.lib.album_meta("alb_1"))
        self.assertEqual(self.lib.count(), 1)
        self.assertEqual(self.lib.remove_album("alb_inexistente"), 0)

    def test_set_album_meta(self):
        self.lib.replace_album("alb_1", {"title": "V"}, [shared_photo("sh_a")])
        self.lib.set_album_meta("alb_1", last_error="fallo", last_attempt=5.0)
        meta = self.lib.album_meta("alb_1")
        self.assertEqual(meta["last_error"], "fallo")
        self.assertEqual(meta["title"], "V")
        self.assertEqual(meta["photo_count"], 1)

    def test_picker_upsert_and_clear(self):
        first = self.lib.upsert_picker_photos([
            {"id": "pk_1", "provider": "picker", "local_file": "pk_1.png"},
            {"id": "pk_2", "provider": "picker", "local_file": "pk_2.jpg"},
        ])
        self.assertEqual(first, {"added": 2, "updated": 0})
        second = self.lib.upsert_picker_photos([{"id": "pk_2", "provider": "picker", "local_file": "pk_2.jpg", "album": "Otro"}])
        self.assertEqual(second, {"added": 0, "updated": 1})
        files = self.lib.clear_picker_photos()
        self.assertEqual(sorted(files), ["pk_1.png", "pk_2.jpg"])
        self.assertEqual(self.lib.count(), 0)
        self.assertEqual(self.lib.clear_picker_photos(), [])

    def test_slideshow_photos_shape(self):
        self.lib.replace_album("alb_1", {"title": "V"}, [shared_photo("sh_a", album="Vacaciones")])
        photos = self.lib.slideshow_photos()
        self.assertEqual(len(photos), 1)
        p = photos[0]
        self.assertEqual(p["id"], "sh_a")
        self.assertEqual(p["path"], "/img/sh_a")
        self.assertEqual(p["album"], "Vacaciones")
        self.assertEqual(p["provider"], "shared")
        self.assertEqual((p["width"], p["height"]), (1920, 1080))
        self.assertNotIn("base_url", p)  # no exponemos la URL remota al QML
        self.assertNotIn("local_file", p)

    def test_persistence_roundtrip(self):
        self.lib.replace_album("alb_1", {"title": "V"}, [shared_photo("sh_a")])
        again = Library(self.path, self.root / "picker")
        self.assertEqual(again.count(), 1)
        self.assertEqual(again.album_meta("alb_1")["title"], "V")
        self.assertGreater(again.revision, 0)

    def test_corrupt_library_is_backed_up_and_reset(self):
        self.lib.replace_album("alb_1", {}, [shared_photo("sh_a")])
        self.path.write_text("{roto", encoding="utf-8")
        recovered = Library(self.path, self.root / "picker")
        self.assertEqual(recovered.count(), 0)
        self.assertTrue((self.root / "library.json.corrupt").is_file())


if __name__ == "__main__":
    unittest.main()
