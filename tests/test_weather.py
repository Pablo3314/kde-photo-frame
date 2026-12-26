import unittest

import requests

from backend.weather import CACHE_SECONDS, OPEN_METEO_URL, WeatherService, describe_wmo, locate_by_ip
from tests.helpers import FakeResponse, FakeSession


class FakeConfig:
    def __init__(self, weather):
        self.data = {"weather": dict(weather)}


def open_meteo_payload(temperature=21.4, apparent=20.0, code=2, is_day=1):
    return {
        "current": {
            "temperature_2m": temperature,
            "apparent_temperature": apparent,
            "is_day": is_day,
            "weather_code": code,
        }
    }


class DescribeWmoTests(unittest.TestCase):
    def test_known_codes(self):
        self.assertEqual(describe_wmo(0), ("Despejado", "sun"))
        self.assertEqual(describe_wmo(2), ("Parcialmente nublado", "partly"))
        self.assertEqual(describe_wmo(45), ("Niebla", "fog"))
        self.assertEqual(describe_wmo(63), ("Lluvia", "rain"))
        self.assertEqual(describe_wmo(75), ("Nieve intensa", "snow"))
        self.assertEqual(describe_wmo(81), ("Chubascos", "showers"))
        self.assertEqual(describe_wmo(95), ("Tormenta", "thunder"))
        self.assertEqual(describe_wmo("61"), ("Lluvia ligera", "rain"))

    def test_unknown_or_invalid_codes(self):
        self.assertEqual(describe_wmo(1234), ("Tiempo variable", "cloud"))
        self.assertEqual(describe_wmo(None), ("Tiempo variable", "cloud"))
        self.assertEqual(describe_wmo("abc"), ("Tiempo variable", "cloud"))


class WeatherServiceTests(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.session = FakeSession()

    def make(self, weather, session=None):
        return WeatherService(FakeConfig(weather), session=session or self.session, clock=lambda: self.now[0], timeout=3.0)

    def test_disabled_does_not_hit_network(self):
        svc = self.make({"enabled": False})
        self.assertEqual(svc.get(), {"enabled": False})
        self.assertEqual(self.session.calls, [])

    def test_enabled_without_location(self):
        svc = self.make({"enabled": True, "latitude": None, "longitude": None})
        result = svc.get()
        self.assertTrue(result["enabled"])
        self.assertFalse(result["available"])
        self.assertIn("ubicación", result["error"])
        self.assertEqual(self.session.calls, [])

    def test_fetch_success(self):
        self.session.add("GET", "api.open-meteo.com", FakeResponse(200, json_data=open_meteo_payload()))
        svc = self.make({"enabled": True, "latitude": 40.4168, "longitude": -3.7038, "place": "Madrid"})
        result = svc.get()
        self.assertTrue(result["available"])
        self.assertEqual(result["temperature"], 21.4)
        self.assertEqual(result["apparent"], 20.0)
        self.assertEqual(result["description"], "Parcialmente nublado")
        self.assertEqual(result["icon"], "partly")
        self.assertEqual(result["code"], 2)
        self.assertTrue(result["is_day"])
        self.assertEqual(result["place"], "Madrid")
        self.assertEqual(result["updated"], 1000.0)
        method, url, kwargs = self.session.calls[0]
        self.assertEqual(url, OPEN_METEO_URL)
        self.assertEqual(kwargs["params"]["latitude"], 40.4168)
        self.assertEqual(kwargs["params"]["longitude"], -3.7038)
        self.assertIn("temperature_2m", kwargs["params"]["current"])
        self.assertEqual(kwargs["params"]["timezone"], "auto")

    def test_cache_and_force(self):
        self.session.add("GET", "api.open-meteo.com", [
            FakeResponse(200, json_data=open_meteo_payload(temperature=10.0)),
            FakeResponse(200, json_data=open_meteo_payload(temperature=15.0)),
        ])
        svc = self.make({"enabled": True, "latitude": 1.0, "longitude": 2.0})
        self.assertEqual(svc.get()["temperature"], 10.0)
        self.now[0] += CACHE_SECONDS - 1
        self.assertEqual(svc.get()["temperature"], 10.0)
        self.assertEqual(self.session.count("GET"), 1)
        self.now[0] += 2  # caducada
        self.assertEqual(svc.get()["temperature"], 15.0)
        self.assertEqual(self.session.count("GET"), 2)
        self.assertEqual(svc.get(force=True)["temperature"], 15.0)
        self.assertEqual(self.session.count("GET"), 3)

    def test_cache_is_keyed_by_coordinates(self):
        self.session.add("GET", "api.open-meteo.com", [
            FakeResponse(200, json_data=open_meteo_payload(temperature=10.0)),
            FakeResponse(200, json_data=open_meteo_payload(temperature=25.0)),
        ])
        config = FakeConfig({"enabled": True, "latitude": 1.0, "longitude": 2.0})
        svc = WeatherService(config, session=self.session, clock=lambda: self.now[0])
        self.assertEqual(svc.get()["temperature"], 10.0)
        config.data["weather"].update({"latitude": 10.0, "longitude": 20.0})
        self.assertEqual(svc.get()["temperature"], 25.0)
        self.assertEqual(self.session.count("GET"), 2)

    def test_stale_cache_used_on_network_failure(self):
        self.session.add("GET", "api.open-meteo.com", [
            FakeResponse(200, json_data=open_meteo_payload(temperature=18.0)),
            requests.ConnectionError("sin red"),
        ])
        svc = self.make({"enabled": True, "latitude": 1.0, "longitude": 2.0, "place": "Sitio"})
        self.assertEqual(svc.get()["temperature"], 18.0)
        self.now[0] += CACHE_SECONDS + 5
        stale = svc.get()
        self.assertTrue(stale["available"])
        self.assertEqual(stale["temperature"], 18.0)
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["place"], "Sitio")

    def test_error_without_cache(self):
        self.session.add("GET", "api.open-meteo.com", FakeResponse(500, text="error"))
        svc = self.make({"enabled": True, "latitude": 1.0, "longitude": 2.0, "place": "Sitio"})
        result = svc.get()
        self.assertTrue(result["enabled"])
        self.assertFalse(result["available"])
        self.assertIn("No se pudo obtener el clima", result["error"])
        self.assertEqual(result["place"], "Sitio")

    def test_malformed_payload_is_an_error(self):
        self.session.add("GET", "api.open-meteo.com", FakeResponse(200, json_data={"current": {}}))
        svc = self.make({"enabled": True, "latitude": 1.0, "longitude": 2.0})
        result = svc.get()
        self.assertFalse(result["available"])

    def test_octet_stream_or_missing_apparent(self):
        payload = {"current": {"temperature_2m": 5, "weather_code": 0, "is_day": 0}}
        self.session.add("GET", "api.open-meteo.com", FakeResponse(200, json_data=payload))
        svc = self.make({"enabled": True, "latitude": 1.0, "longitude": 2.0})
        result = svc.get()
        self.assertTrue(result["available"])
        self.assertIsNone(result["apparent"])
        self.assertFalse(result["is_day"])
        self.assertEqual(result["description"], "Despejado")


class LocateByIpTests(unittest.TestCase):
    def test_prefers_ipwho(self):
        session = FakeSession()
        session.add("GET", "ipwho.is", FakeResponse(200, json_data={
            "success": True, "latitude": 40.4, "longitude": -3.7, "city": "Madrid", "region": "Madrid", "country": "España",
        }))
        result = locate_by_ip(session=session, timeout=1)
        self.assertEqual(result, {"latitude": 40.4, "longitude": -3.7, "place": "Madrid, Madrid, España"})
        self.assertEqual(session.count("GET", "ipapi.co"), 0)

    def test_falls_back_to_ipapi(self):
        session = FakeSession()
        session.add("GET", "ipwho.is", FakeResponse(200, json_data={"success": False}))
        session.add("GET", "ipapi.co", FakeResponse(200, json_data={
            "latitude": 48.85, "longitude": 2.35, "city": "París", "region": "Isla de Francia", "country_name": "Francia",
        }))
        result = locate_by_ip(session=session, timeout=1)
        self.assertEqual(result["place"], "París, Isla de Francia, Francia")
        self.assertEqual(result["latitude"], 48.85)

    def test_place_fallback_when_no_city(self):
        session = FakeSession()
        session.add("GET", "ipwho.is", FakeResponse(200, json_data={"success": True, "latitude": 1, "longitude": 2}))
        self.assertEqual(locate_by_ip(session=session, timeout=1)["place"], "Mi ubicación")

    def test_both_providers_fail(self):
        session = FakeSession()
        session.add("GET", "ipwho.is", requests.Timeout("lento"))
        session.add("GET", "ipapi.co", FakeResponse(503, text="no"))
        with self.assertRaises(RuntimeError) as ctx:
            locate_by_ip(session=session, timeout=1)
        self.assertIn("No se pudo detectar la ubicación", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
