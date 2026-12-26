#!/usr/bin/env python3
"""Ventana de inicio de sesión en Google Fotos para el «modo web» del Marco.

Se usa QWebEngine (el navegador integrado de Qt) solo para que inicies sesión
en tu cuenta de Google. Al pulsar «Guardar sesión y cerrar» se envían las
cookies al servicio local (que nunca las muestra ni las comparte) y se cierra
la ventana: el pase de diapositivas sigue siendo nativo para gastar la menor
RAM posible y las fotos se piden a Google una a una bajo demanda.

Perfil de navegador: sin persistencia en disco (off-the-record). Las cookies
se guardan cifradas por permisos en el archivo de sesión del servicio (0600).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer, QUrl, Qt, QByteArray  # noqa: E402
from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtNetwork import QNetworkCookie  # noqa: E402
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile  # noqa: E402
from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from backend.paths import Paths  # noqa: E402
from backend.providers import google_web  # noqa: E402

PHOTOS_URL = "https://photos.google.com/"
LOGIN_URL = (
    "https://accounts.google.com/ServiceLogin"
    "?service=lh2"
    "&passive=1209600"
    "&continue=https://photos.google.com/"
    "&followup=https://photos.google.com/"
)
ICON_FILE = ROOT / "assets" / "photoframe.svg"
DEFAULT_BACKEND = "http://127.0.0.1:8765"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="photoframe-web-login",
        description="Inicia sesión en Google Fotos para el Marco de Fotos (modo web)",
    )
    parser.add_argument(
        "--backend-url",
        default=os.environ.get("PHOTOFRAME_BACKEND_URL", DEFAULT_BACKEND),
        help="URL del servicio local del Marco de Fotos",
    )
    parser.add_argument("--url", default=os.environ.get("PHOTOFRAME_WEBLOGIN_URL", LOGIN_URL))
    parser.add_argument("--screenshot", metavar="RUTA", help="Guardar captura de la ventana y salir (pruebas)")
    parser.add_argument("--test-ms", type=int, default=5000, help="Espera antes de la captura (pruebas)")
    return parser.parse_args(argv)


def _text(value: Any) -> str:
    """Convierte QByteArray/bytes/str de Qt a str."""
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8", "replace")
    try:
        return bytes(value).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return str(value)


def _realistic_ua(default_ua: str) -> str:
    """Quita la marca QtWebEngine del User-Agent para que Google acepte el inicio de sesión."""
    ua = default_ua
    for token in ("QtWebEngine/",):
        while token in ua:
            start = ua.index(token)
            end = ua.find(" ", start)
            if end < 0:
                ua = ua[:start].rstrip()
                break
            ua = (ua[:start] + ua[end + 1 :]).strip()
    ua = ua.replace("  ", " ")
    return ua or google_web.BROWSER_UA


class LoginWindow(QMainWindow):
    def __init__(self, backend_url: str, start_url: str):
        super().__init__()
        self.backend_url = backend_url.rstrip("/")
        self.start_url = start_url
        self._cookies: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._saving = False

        self.setWindowTitle("Marco de Fotos · Iniciar sesión en Google Fotos")
        self.resize(1120, 780)
        if ICON_FILE.is_file():
            self.setWindowIcon(QIcon(str(ICON_FILE)))

        # Perfil off-the-record: nada de caché ni cookies persistidas por Qt.
        self.profile = QWebEngineProfile(self)
        self.ua = _realistic_ua(self.profile.httpUserAgent())
        self.profile.setHttpUserAgent(self.ua)
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.NoPersistentCookies)
        self.profile.cookieStore().cookieAdded.connect(self._on_cookie_added)

        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = QLabel(
            "Inicia sesión en tu cuenta de Google Fotos. Cuando veas tus fotos, pulsa «Guardar sesión y cerrar»."
        )
        header.setWordWrap(True)
        header.setStyleSheet("font-weight: 600; font-size: 13px;")
        layout.addWidget(header)

        self.view = QWebEngineView(central)
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        layout.addWidget(self.view, 1)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.status = QLabel("Cargando Google Fotos…")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("color: palette(mid);")
        self.status.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        footer.addWidget(self.status, 1)

        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.clicked.connect(self.close)
        footer.addWidget(self.cancel_button)

        self.save_button = QPushButton("Guardar sesión y cerrar")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save_clicked)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        self.setCentralWidget(central)

        self.view.urlChanged.connect(self._on_url_changed)
        self.view.loadFinished.connect(self._on_load_finished)

        # Precargamos cookies guardadas ANTES de navegar; si no hay sesión previa,
        # vamos directamente al formulario de inicio de sesión de Google.
        has_saved = self._preload_saved_cookies()
        initial_url = PHOTOS_URL if (has_saved and start_url == LOGIN_URL) else start_url
        self.view.setUrl(QUrl(initial_url))

    # ---------------------------------------------------------- cookies
    def _preload_saved_cookies(self) -> bool:
        try:
            paths = Paths.default()
            session = google_web.load_session_file(paths.web_session_file)
        except Exception:  # noqa: BLE001
            return False
        if not session:
            return False
        cookies = session.get("cookies", [])
        if not cookies:
            return False
        store = self.profile.cookieStore()
        origin = QUrl(PHOTOS_URL)
        loaded = 0
        for item in cookies:
            try:
                cookie = QNetworkCookie(
                    str(item["name"]).encode("utf-8"), str(item.get("value", "")).encode("utf-8")
                )
                cookie.setDomain(str(item.get("domain") or ".google.com"))
                cookie.setPath(str(item.get("path") or "/"))
                cookie.setSecure(bool(item.get("secure", True)))
                cookie.setHttpOnly(bool(item.get("http_only", False)))
                expiration = item.get("expiration")
                if isinstance(expiration, (int, float)) and expiration > 0:
                    from PySide6.QtCore import QDateTime

                    cookie.setExpirationDate(QDateTime.fromSecsSinceEpoch(int(expiration)))
                store.setCookie(cookie, origin)
                loaded += 1
            except Exception:  # noqa: BLE001 - una cookie rara no debe impedir abrir la ventana
                continue
        return loaded > 0

    def _on_cookie_added(self, cookie: QNetworkCookie) -> None:
        try:
            name = _text(cookie.name())
            value = _text(cookie.value())
            domain = str(cookie.domain() or ".google.com").lower()
            path = str(cookie.path() or "/")
            if not name or not domain or "google.com" not in domain:
                return
            record: dict[str, Any] = {
                "name": name,
                "value": value,
                "domain": domain,
                "path": path,
                "secure": bool(cookie.isSecure()),
                "http_only": bool(cookie.isHttpOnly()),
            }
            try:
                exp = cookie.expirationDate()
                if exp.isValid():
                    record["expiration"] = float(exp.toSecsSinceEpoch())
            except Exception:  # noqa: BLE001
                pass
            self._cookies[(name, domain, path)] = record
        except Exception:  # noqa: BLE001
            pass

    def _collect_cookies(self) -> list[dict[str, Any]]:
        return list(self._cookies.values())

    # ------------------------------------------------------------- eventos
    def _on_url_changed(self, url: QUrl) -> None:
        host = (url.host() or "").lower()
        if host.endswith("photos.google.com"):
            self.status.setText("Cuando veas tus fotos, pulsa «Guardar sesión y cerrar».")
        elif host.endswith("google.com"):
            self.status.setText("Escribe tu cuenta y contraseña de Google en la página.")
        else:
            self.status.setText(url.toString()[:120])

    def _on_load_finished(self, ok: bool) -> None:
        if not ok:
            self.status.setText(
                "No se pudo cargar la página de Google. Comprueba tu conexión a Internet y vuelve a intentarlo."
            )

    def _set_saving(self, saving: bool) -> None:
        self._saving = saving
        self.save_button.setEnabled(not saving)
        self.cancel_button.setEnabled(not saving)

    def _save_clicked(self) -> None:
        if self._saving:
            return
        self._set_saving(True)
        self.status.setText("Guardando la sesión…")
        # loadAllCookies vuelve a emitir cookieAdded con todas las cookies del perfil.
        self.profile.cookieStore().loadAllCookies()
        QTimer.singleShot(450, self._post_session)

    def _post_session(self) -> None:
        cookies = self._collect_cookies()
        if not cookies:
            self._set_saving(False)
            self.status.setText(
                "Todavía no hay cookies de Google: inicia sesión en la página antes de guardar."
            )
            return
        try:
            import requests

            response = requests.post(
                self.backend_url + "/api/web/session",
                json={"cookies": cookies, "user_agent": self.ua},
                timeout=25,
            )
            try:
                data = response.json()
            except ValueError:
                data = None
            if response.status_code == 200 and isinstance(data, dict) and data.get("ok"):
                self.status.setText("Sesión guardada. Sincronizando tus fotos…")
                QTimer.singleShot(700, self.close)
                return
            message = ""
            if isinstance(data, dict):
                message = str(data.get("error") or "")
            if not message:
                message = f"el servicio respondió HTTP {response.status_code}"
            self.status.setText(f"No se pudo guardar la sesión: {message}")
        except Exception as exc:  # noqa: BLE001
            self.status.setText(
                "No se pudo contactar con el servicio local de Marco de Fotos. "
                "Comprueba que está en marcha (systemctl --user status photoframe). "
                f"Detalle: {exc}"
            )
        self._set_saving(False)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    QApplication.setApplicationName("photoframe")
    QApplication.setApplicationDisplayName("Marco de Fotos · Iniciar sesión")
    QApplication.setOrganizationName("PhotoFrame")
    try:
        QApplication.setDesktopFileName("photoframe")
    except Exception:  # noqa: BLE001
        pass
    app = QApplication(sys.argv[:1])
    window = LoginWindow(args.backend_url, args.url)
    window.show()

    if args.screenshot:
        def shot() -> None:
            target = Path(args.screenshot).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            pixmap = window.grab()
            if not pixmap.isNull() and pixmap.save(str(target)):
                print(f"Captura guardada: {target} ({pixmap.width()}x{pixmap.height()})")
            else:
                print("No se pudo guardar la captura", file=sys.stderr)
            window.close()
            app.quit()

        QTimer.singleShot(max(500, args.test_ms), shot)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
