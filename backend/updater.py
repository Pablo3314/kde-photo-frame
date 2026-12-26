"""Comprobación y actualización automática desde GitHub Releases (solo versiones estables)."""

from __future__ import annotations

import os
import re
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

from . import __version__

GITHUB_REPO = "Pablo3314/kde-photo-frame"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
_VERSION_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


class UpdateError(RuntimeError):
    """No se pudo comprobar o instalar la actualización."""


def parse_version(value: str | None) -> tuple[int, int, int] | None:
    """Convierte «v1.2.3» o «1.2.3» en una tupla. Ignora prereleases (beta/rc)."""
    if not value or not isinstance(value, str):
        return None
    match = _VERSION_RE.match(value.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def is_newer_version(latest: str | None, current: str | None = __version__) -> bool:
    latest_t = parse_version(latest)
    current_t = parse_version(current)
    if latest_t is None or current_t is None:
        return False
    return latest_t > current_t


def check_latest_release(
    current_version: str = __version__,
    session: Any = None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Consulta la última release estable publicada en GitHub."""
    client = session or requests
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"kde-photo-frame/{current_version}",
    }
    try:
        response = client.get(LATEST_RELEASE_URL, headers=headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"No se pudo conectar con GitHub: {exc}") from exc

    if response.status_code == 404:
        return {
            "ok": True,
            "current_version": current_version,
            "latest_version": current_version,
            "tag": None,
            "update_available": False,
            "checked_at": time.time(),
            "release_url": f"https://github.com/{GITHUB_REPO}/releases",
            "tarball_url": None,
            "notes": "",
        }
    if response.status_code >= 300:
        raise UpdateError(f"GitHub respondió con HTTP {response.status_code}")

    try:
        data = response.json()
    except ValueError as exc:
        raise UpdateError("Respuesta inválida de GitHub") from exc

    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return {
            "ok": True,
            "current_version": current_version,
            "latest_version": current_version,
            "tag": None,
            "update_available": False,
            "checked_at": time.time(),
            "release_url": f"https://github.com/{GITHUB_REPO}/releases",
            "tarball_url": None,
            "notes": "",
        }

    tag = str(data.get("tag_name") or "").strip()
    latest_parsed = parse_version(tag)
    latest_version = f"{latest_parsed[0]}.{latest_parsed[1]}.{latest_parsed[2]}" if latest_parsed else tag.lstrip("v")
    return {
        "ok": True,
        "current_version": current_version,
        "latest_version": latest_version,
        "tag": tag,
        "update_available": is_newer_version(tag, current_version),
        "checked_at": time.time(),
        "release_url": str(data.get("html_url") or f"https://github.com/{GITHUB_REPO}/releases"),
        "tarball_url": str(data.get("tarball_url") or "") or None,
        "notes": str(data.get("body") or "")[:600],
    }


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    dest_resolved = dest.resolve()
    for member in tar.getmembers():
        member_path = (dest / member.name).resolve()
        if not str(member_path).startswith(str(dest_resolved) + os.sep) and member_path != dest_resolved:
            raise UpdateError("El paquete de actualización contiene rutas no seguras.")
    tar.extractall(dest)


def install_release_tarball(
    tarball_url: str,
    session: Any = None,
    timeout: float = 45.0,
) -> dict[str, Any]:
    """Descarga una release oficial de GitHub y ejecuta install.sh para actualizar."""
    if not tarball_url or not tarball_url.startswith(f"https://api.github.com/repos/{GITHUB_REPO}/"):
        raise UpdateError("La dirección de descarga no pertenece al repositorio oficial.")

    client = session or requests
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"kde-photo-frame/{__version__}",
    }
    try:
        response = client.get(tarball_url, headers=headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"No se pudo descargar la actualización: {exc}") from exc

    if response.status_code >= 300:
        raise UpdateError(f"No se pudo descargar la actualización (HTTP {response.status_code})")

    with tempfile.TemporaryDirectory(prefix="photoframe-update-") as tmp:
        tmp_path = Path(tmp)
        archive = tmp_path / "release.tar.gz"
        archive.write_bytes(response.content)
        extract_dir = tmp_path / "src"
        extract_dir.mkdir()
        try:
            with tarfile.open(archive, "r:gz") as tar:
                _safe_extract(tar, extract_dir)
        except tarfile.TarError as exc:
            raise UpdateError(f"El paquete descargado está dañado: {exc}") from exc

        candidates = list(extract_dir.glob("*/install.sh"))
        if not candidates:
            raise UpdateError("El paquete no contiene install.sh.")
        install_script = candidates[0]
        os.chmod(install_script, 0o755)
        result = subprocess.run(
            ["bash", str(install_script)],
            cwd=str(install_script.parent),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[-240:]
            raise UpdateError(f"Falló install.sh (código {result.returncode}): {detail}")

    return {"ok": True, "updated": True}
