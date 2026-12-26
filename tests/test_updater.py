"""Tests del comprobador de actualizaciones desde GitHub Releases."""

from __future__ import annotations

import unittest

from backend import updater


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self, resp: _FakeResp):
        self._resp = resp

    def get(self, url: str, headers=None, timeout=None):  # noqa: ANN001
        return self._resp


class UpdaterTests(unittest.TestCase):
    def test_parse_version(self) -> None:
        self.assertEqual(updater.parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(updater.parse_version("1.0.0"), (1, 0, 0))
        self.assertIsNone(updater.parse_version("v1.2.3-beta.1"))
        self.assertIsNone(updater.parse_version("invalid"))

    def test_is_newer_version(self) -> None:
        self.assertTrue(updater.is_newer_version("v1.0.1", "1.0.0"))
        self.assertTrue(updater.is_newer_version("v2.0.0", "1.9.9"))
        self.assertFalse(updater.is_newer_version("v1.0.0", "1.0.0"))
        self.assertFalse(updater.is_newer_version("v0.9.9", "1.0.0"))
        self.assertFalse(updater.is_newer_version("v1.1.0-rc1", "1.0.0"))

    def test_check_latest_release_finds_update(self) -> None:
        resp = _FakeResp(
            200,
            {
                "tag_name": "v1.1.0",
                "html_url": "https://github.com/Pablo3314/kde-photo-frame/releases/tag/v1.1.0",
                "tarball_url": "https://api.github.com/repos/Pablo3314/kde-photo-frame/tarball/v1.1.0",
                "draft": False,
                "prerelease": False,
                "body": "Mejoras varias",
            },
        )
        info = updater.check_latest_release("1.0.0", session=_FakeSession(resp))
        self.assertTrue(info["update_available"])
        self.assertEqual(info["latest_version"], "1.1.0")
        self.assertEqual(info["tag"], "v1.1.0")

    def test_check_latest_release_ignores_prerelease(self) -> None:
        resp = _FakeResp(
            200,
            {"tag_name": "v2.0.0", "draft": False, "prerelease": True},
        )
        info = updater.check_latest_release("1.0.0", session=_FakeSession(resp))
        self.assertFalse(info["update_available"])

    def test_install_rejects_non_official_url(self) -> None:
        with self.assertRaises(updater.UpdateError):
            updater.install_release_tarball("https://evil.example.com/release.tar.gz")
