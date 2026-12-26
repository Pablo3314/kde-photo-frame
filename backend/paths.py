"""Rutas de configuración y datos del servicio."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Paths:
    """Directorios usados por el servicio.

    Se pueden inyectar en tests o sobreescribir con las variables de entorno
    ``PHOTOFRAME_CONFIG_DIR`` y ``PHOTOFRAME_DATA_DIR``.
    """

    config_dir: Path
    data_dir: Path

    @property
    def config_file(self) -> Path:
        return self.config_dir / "config.json"

    @property
    def credentials_file(self) -> Path:
        return self.config_dir / "credentials.json"

    @property
    def library_file(self) -> Path:
        return self.data_dir / "library.json"

    @property
    def web_session_file(self) -> Path:
        """Cookies de la sesión web de Google Fotos (modo web, permisos 0600)."""
        return self.data_dir / "web_session.json"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def library_dir(self) -> Path:
        return self.data_dir / "picker"

    @property
    def web_dir(self) -> Path:
        return Path(__file__).resolve().parent / "web"

    @property
    def install_root(self) -> Path:
        """Directorio raíz de la instalación (contiene backend/ y frame/)."""
        return Path(__file__).resolve().parent.parent

    def ensure(self) -> None:
        for directory in (self.config_dir, self.data_dir, self.cache_dir, self.library_dir):
            directory.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(directory, 0o700)
            except OSError:
                pass

    @classmethod
    def default(cls) -> "Paths":
        config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        config_dir = Path(os.environ.get("PHOTOFRAME_CONFIG_DIR") or Path(config_home) / "photoframe")
        data_dir = Path(os.environ.get("PHOTOFRAME_DATA_DIR") or Path(data_home) / "photoframe")
        return cls(config_dir=config_dir.expanduser(), data_dir=data_dir.expanduser())
