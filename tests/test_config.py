import json
import tempfile
import unittest
from pathlib import Path

from backend.config import ConfigError, ConfigManager, DEFAULT_CONFIG, normalize_config, validate_config


class ValidateConfigTests(unittest.TestCase):
    def test_defaults_are_valid(self):
        cfg = normalize_config({})
        self.assertEqual(cfg["appearance"]["slide_interval"], 20)
        self.assertEqual(cfg["appearance"]["clock_corner"], "topRight")
        self.assertEqual(cfg["server"]["host"], "127.0.0.1")
        self.assertEqual(cfg["server"]["port"], 8765)
        self.assertFalse(cfg["weather"]["enabled"])

    def test_unknown_keys_are_ignored_and_known_ones_merged(self):
        cfg = normalize_config({"appearance": {"slide_interval": 30, "inventada": 1}, "otra": True})
        self.assertEqual(cfg["appearance"]["slide_interval"], 30)
        self.assertNotIn("inventada", cfg["appearance"])
        self.assertNotIn("otra", cfg)

    def test_slide_interval_bounds(self):
        for bad in (4, 3601, "20", True, None):
            with self.subTest(bad=bad):
                with self.assertRaises(ConfigError):
                    normalize_config({"appearance": {"slide_interval": bad}})
        self.assertEqual(normalize_config({"appearance": {"slide_interval": 5}})["appearance"]["slide_interval"], 5)
        self.assertEqual(normalize_config({"appearance": {"slide_interval": 3600}})[ "appearance"]["slide_interval"], 3600)

    def test_float_interval_is_truncated_to_int(self):
        self.assertEqual(normalize_config({"appearance": {"slide_interval": 12.9}})["appearance"]["slide_interval"], 12)

    def test_enum_fields(self):
        with self.assertRaises(ConfigError):
            normalize_config({"appearance": {"transition": "zoom"}})
        with self.assertRaises(ConfigError):
            normalize_config({"appearance": {"fit_mode": "stretch"}})
        with self.assertRaises(ConfigError):
            normalize_config({"appearance": {"clock_corner": "center"}})

    def test_dim_and_booleans(self):
        with self.assertRaises(ConfigError):
            normalize_config({"appearance": {"dim": 0.9}})
        with self.assertRaises(ConfigError):
            normalize_config({"appearance": {"dim": -0.1}})
        with self.assertRaises(ConfigError):
            normalize_config({"appearance": {"show_clock": "sí"}})
        self.assertEqual(normalize_config({"appearance": {"dim": 0.85}})["appearance"]["dim"], 0.85)

    def test_sync_and_cache_bounds(self):
        with self.assertRaises(ConfigError):
            normalize_config({"sync": {"interval_minutes": 1}})
        with self.assertRaises(ConfigError):
            normalize_config({"cache": {"max_mb": 10}})
        self.assertEqual(normalize_config({"sync": {"interval_minutes": 5.7}})["sync"]["interval_minutes"], 5)
        self.assertEqual(normalize_config({"cache": {"max_mb": 64}})["cache"]["max_mb"], 64)

    def test_weather_validation(self):
        cfg = normalize_config({"weather": {"enabled": True, "latitude": 40.4, "longitude": -3.7, "place": "Madrid"}})
        self.assertTrue(cfg["weather"]["enabled"])
        self.assertEqual(cfg["weather"]["place"], "Madrid")
        with self.assertRaises(ConfigError):
            normalize_config({"weather": {"latitude": 91}})
        with self.assertRaises(ConfigError):
            normalize_config({"weather": {"longitude": -181}})
        with self.assertRaises(ConfigError):
            normalize_config({"weather": {"enabled": 1}})
        with self.assertRaises(ConfigError):
            normalize_config({"weather": {"place": "x" * 121}})

    def test_picker_credentials_are_trimmed(self):
        cfg = normalize_config({"picker": {"client_id": "  abc  ", "client_secret": " s3cr3t "}})
        self.assertEqual(cfg["picker"], {"client_id": "abc", "client_secret": "s3cr3t"})
        with self.assertRaises(ConfigError):
            normalize_config({"picker": {"client_id": 123}})

    def test_server_only_localhost(self):
        for host in ("0.0.0.0", "192.168.1.5", "example.com"):
            with self.subTest(host=host):
                with self.assertRaises(ConfigError):
                    normalize_config({"server": {"host": host}})
        for bad_port in (80, 1023, 65536, "8765", True):
            with self.subTest(port=bad_port):
                with self.assertRaises(ConfigError):
                    normalize_config({"server": {"port": bad_port}})
        self.assertEqual(normalize_config({"server": {"host": "localhost", "port": 1024}})["server"]["port"], 1024)

    def test_albums_must_be_list_of_objects_with_url(self):
        with self.assertRaises(ConfigError):
            normalize_config({"albums": {"url": "x"}})
        with self.assertRaises(ConfigError):
            normalize_config({"albums": [{"title": "sin url"}]})
        cfg = normalize_config({"albums": [{"id": "alb_1", "url": "https://photos.app.goo.gl/abcd"}]})
        self.assertEqual(len(cfg["albums"]), 1)

    def test_validate_requires_dict(self):
        with self.assertRaises(ConfigError):
            validate_config([])  # type: ignore[arg-type]
        # validate_config espera la configuración ya completa
        self.assertIs(validate_config(normalize_config({}))["version"], 1)


class ConfigManagerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.path = self.dir / "config.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_creates_defaults_without_writing(self):
        mgr = ConfigManager(self.path)
        self.assertEqual(mgr.data, DEFAULT_CONFIG)
        self.assertFalse(self.path.exists())

    def test_update_persists_and_returns_copy(self):
        mgr = ConfigManager(self.path)
        mgr.update({"appearance": {"slide_interval": 45, "show_clock": False}})
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["appearance"]["slide_interval"], 45)
        self.assertFalse(data["appearance"]["show_clock"])
        self.assertEqual(data["appearance"]["dim"], 0.35)  # resto de valores por defecto
        # el manager devuelve copias: mutarlas no afecta al estado interno
        snapshot = mgr.data
        snapshot["appearance"]["slide_interval"] = 999
        self.assertEqual(mgr.data["appearance"]["slide_interval"], 45)
        # permisos restrictivos
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_update_cannot_replace_albums_or_server(self):
        mgr = ConfigManager(self.path)
        mgr.mutate(lambda cfg: cfg["albums"].append({"id": "alb_1", "url": "https://photos.app.goo.gl/abcd"}))
        mgr.update({"albums": [], "server": {"port": 9999}})
        self.assertEqual(len(mgr.data["albums"]), 1)
        self.assertEqual(mgr.data["server"]["port"], 8765)

    def test_invalid_update_keeps_previous_config(self):
        mgr = ConfigManager(self.path)
        with self.assertRaises(ConfigError):
            mgr.update({"appearance": {"slide_interval": 2}})
        self.assertEqual(mgr.data["appearance"]["slide_interval"], 20)
        self.assertFalse(self.path.exists())

    def test_mutate_writes_and_reloads(self):
        mgr = ConfigManager(self.path)
        mgr.mutate(lambda cfg: cfg["weather"].update({"enabled": True, "latitude": 1.5, "longitude": 2.5}))
        again = ConfigManager(self.path)
        self.assertTrue(again.data["weather"]["enabled"])
        self.assertEqual(again.data["weather"]["latitude"], 1.5)

    def test_corrupt_file_raises(self):
        self.path.write_text("{no es json", encoding="utf-8")
        with self.assertRaises(ConfigError):
            ConfigManager(self.path)

    def test_invalid_file_content_raises(self):
        self.path.write_text(json.dumps({"server": {"port": 1}}), encoding="utf-8")
        with self.assertRaises(ConfigError):
            ConfigManager(self.path)


if __name__ == "__main__":
    unittest.main()
