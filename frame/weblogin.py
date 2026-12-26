#!/usr/bin/env python3
"""Asistente ligero para conectar la sesión web de Google Fotos desde tu navegador habitual.

Google bloquea el inicio de sesión dentro de navegadores integrados (como
QWebEngine) mostrando «Es posible que este navegador o aplicación no sea
seguro». Por eso esta ventana abre Google Fotos en tu navegador predeterminado
y te permite importar tus cookies de forma manual y local (sin guardar tu
contraseña y con permisos 0600).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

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
        description="Conecta tu sesión de Google Fotos desde el navegador predeterminado",
    )
    parser.add_argument(
        "--backend-url",
        default=os.environ.get("PHOTOFRAME_BACKEND_URL", DEFAULT_BACKEND),
        help="URL del servicio local del Marco de Fotos",
    )
    parser.add_argument("--url", default=os.environ.get("PHOTOFRAME_WEBLOGIN_URL", LOGIN_URL))
    parser.add_argument("--no-open", action="store_true", help="No abrir el navegador automáticamente al iniciar")
    parser.add_argument("--screenshot", metavar="RUTA", help="Guardar captura de la ventana y salir (pruebas)")
    parser.add_argument("--test-ms", type=int, default=800, help="Espera antes de la captura (pruebas)")
    return parser.parse_args(argv)


def parse_cookies_input(raw: str) -> list[dict[str, Any]]:
    """Parsea cookies desde formato Netscape cookies.txt, JSON o cabecera Cookie."""
    text = (raw or "").strip()
    if not text:
        return []

    # 1) Formato JSON (lista de objetos cookie).
    if text.startswith("["):
        try:
            data = json.loads(text)
            if isinstance(data, list):
                out: list[dict[str, Any]] = []
                for item in data:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name", "")).strip()
                    value = str(item.get("value", ""))
                    if not name:
                        continue
                    domain = str(item.get("domain") or ".google.com").lower()
                    if "google.com" not in domain:
                        continue
                    rec: dict[str, Any] = {
                        "name": name,
                        "value": value,
                        "domain": domain,
                        "path": str(item.get("path") or "/"),
                        "secure": bool(item.get("secure", True)),
                        "http_only": bool(item.get("http_only", item.get("httpOnly", False))),
                    }
                    exp = item.get("expiration", item.get("expirationDate"))
                    if isinstance(exp, (int, float)) and exp > 0:
                        rec["expiration"] = float(exp)
                    out.append(rec)
                if out:
                    return out
        except json.JSONDecodeError:
            pass

    # 2) Formato Netscape cookies.txt (7 columnas separadas por tabulador).
    netscape: list[dict[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        http_only = False
        if stripped.startswith("#HttpOnly_"):
            http_only = True
            stripped = stripped[len("#HttpOnly_"):]
        elif stripped.startswith("#"):
            continue
        parts = stripped.split("\t")
        if len(parts) < 7:
            continue
        domain, _flag, path, secure, exp_s, name, value = parts[:7]
        domain = domain.strip().lower()
        name = name.strip()
        if not name or "google.com" not in domain:
            continue
        rec = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": path.strip() or "/",
            "secure": secure.strip().upper() == "TRUE",
            "http_only": http_only,
        }
        try:
            exp_val = float(exp_s)
            if exp_val > 0:
                rec["expiration"] = exp_val
        except ValueError:
            pass
        netscape.append(rec)
    if netscape:
        return netscape

    # 3) Cabecera HTTP «Cookie: SID=...; HSID=...; ...».
    header = text
    if header.lower().startswith("cookie:"):
        header = header[7:].strip()
    header = " ".join(part.strip() for part in header.splitlines())
    cookies: list[dict[str, Any]] = []
    for chunk in header.split(";"):
        chunk = chunk.strip()
        if "=" not in chunk:
            continue
        name, value = chunk.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name:
            continue
        cookies.append(
            {
                "name": name,
                "value": value,
                "domain": ".google.com",
                "path": "/",
                "secure": True,
                "http_only": False,
            }
        )
    return cookies


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    from PySide6.QtCore import QTimer, QUrl  # noqa: E402
    from PySide6.QtGui import QDesktopServices, QIcon  # noqa: E402
    from PySide6.QtWidgets import (  # noqa: E402
        QApplication,
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QVBoxLayout,
        QWidget,
    )

    from backend.providers import google_web  # noqa: E402

    class LoginWindow(QMainWindow):
        def __init__(self, backend_url: str, start_url: str, auto_open: bool):
            super().__init__()
            self.backend_url = backend_url.rstrip("/")
            self.start_url = start_url
            self._saving = False

            self.setWindowTitle("Marco de Fotos · Conectar Google Fotos")
            self.resize(680, 520)
            if ICON_FILE.is_file():
                self.setWindowIcon(QIcon(str(ICON_FILE)))

            central = QWidget(self)
            layout = QVBoxLayout(central)
            layout.setContentsMargins(18, 16, 18, 16)
            layout.setSpacing(12)

            title = QLabel("Inicia sesión en tu navegador predeterminado")
            title.setStyleSheet("font-size: 16px; font-weight: 600;")
            layout.addWidget(title)

            info = QLabel(
                "Google bloquea el inicio de sesión en navegadores integrados (mostrando «este navegador "
                "no es seguro»). Para evitarlo, abre Google Fotos en tu navegador habitual y después importa "
                "aquí tus cookies de sesión.\n\n"
                "1. Pulsa «Abrir Google Fotos en el navegador» e inicia sesión en tu cuenta.\n"
                "2. Exporta **TODAS** las cookies con una extensión local (en «Get cookies.txt LOCALLY» pulsa "
                "«Export All Cookies», no solo «Export» de la pestaña actual) para incluir también las cookies "
                "de photos.fife.usercontent.google.com que permiten descargar cada foto.\n"
                "3. Selecciona el archivo cookies.txt o pega el contenido abajo y pulsa «Guardar sesión»."
            )
            info.setWordWrap(True)
            info.setStyleSheet("line-height: 1.35;")
            layout.addWidget(info)

            browser_row = QHBoxLayout()
            self.open_button = QPushButton("Abrir Google Fotos en el navegador")
            self.open_button.clicked.connect(self._open_browser)
            browser_row.addWidget(self.open_button)

            self.file_button = QPushButton("Importar archivo cookies.txt…")
            self.file_button.clicked.connect(self._import_file)
            browser_row.addWidget(self.file_button)
            browser_row.addStretch(1)
            layout.addLayout(browser_row)

            self.input = QPlainTextEdit(central)
            self.input.setPlaceholderText(
                "Pega aquí el contenido de cookies.txt (Netscape), JSON o la cabecera «Cookie: SID=...; HSID=...»"
            )
            layout.addWidget(self.input, 1)

            note = QLabel(
                "Las cookies se guardan únicamente en este equipo (~/.local/share/photoframe/web_session.json, "
                "permisos 0600) y solo se envían a Google Fotos. Si prefieres no usar cookies, puedes usar la "
                "Google Photos Picker API oficial en la pestaña Fotos del widget."
            )
            note.setWordWrap(True)
            note.setStyleSheet("font-size: 11px; color: #b8bece;")
            layout.addWidget(note)

            footer = QHBoxLayout()
            self.status = QLabel("Listo para conectar tu cuenta.")
            self.status.setWordWrap(True)
            self.status.setStyleSheet("color: #cfd4e2;")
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

            if auto_open:
                QTimer.singleShot(250, self._open_browser)

        def _open_browser(self) -> None:
            ok = QDesktopServices.openUrl(QUrl(self.start_url))
            if ok:
                self.status.setText("Se abrió Google Fotos en tu navegador predeterminado.")
            else:
                self.status.setText(f"No se pudo abrir el navegador. Abre manualmente: {self.start_url}")

        def _import_file(self) -> None:
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Seleccionar archivo de cookies",
                str(Path.home()),
                "Archivos de cookies (*.txt *.json);;Todos los archivos (*)",
            )
            if not path:
                return
            try:
                content = Path(path).read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                self.status.setText(f"No se pudo leer el archivo: {exc}")
                return
            self.input.setPlainText(content)
            parsed = parse_cookies_input(content)
            if parsed:
                self.status.setText(f"Archivo cargado ({len(parsed)} cookies de Google). Pulsa «Guardar sesión y cerrar».")
            else:
                self.status.setText("No se encontraron cookies de Google válidas en ese archivo.")

        def _set_saving(self, saving: bool) -> None:
            self._saving = saving
            self.save_button.setEnabled(not saving)
            self.cancel_button.setEnabled(not saving)
            self.file_button.setEnabled(not saving)

        def _save_clicked(self) -> None:
            if self._saving:
                return
            cookies = parse_cookies_input(self.input.toPlainText())
            if not cookies:
                self.status.setText("No se encontraron cookies de Google válidas. Revisa el texto pegado o el archivo.")
                return
            self._set_saving(True)
            self.status.setText("Guardando la sesión…")
            try:
                import requests

                response = requests.post(
                    self.backend_url + "/api/web/session",
                    json={"cookies": cookies, "user_agent": google_web.BROWSER_UA},
                    timeout=15,
                )
            except Exception as exc:  # noqa: BLE001
                self._set_saving(False)
                self.status.setText(f"No se pudo contactar con el servicio local: {exc}")
                return

            if response.status_code >= 300:
                self._set_saving(False)
                detail = response.text[:180]
                try:
                    data = response.json()
                    if isinstance(data, dict) and data.get("error"):
                        detail = str(data["error"])
                except ValueError:
                    pass
                self.status.setText(f"No se pudo guardar la sesión: {detail}")
                return

            self.status.setText("Sesión guardada. Sincronizando tu biblioteca…")
            QTimer.singleShot(500, self.close)

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Marco de Fotos")
    auto_open = (not args.no_open) and (not args.screenshot)
    win = LoginWindow(args.backend_url, args.url, auto_open=auto_open)
    win.show()

    if args.screenshot:
        def snap() -> None:
            win.grab().save(args.screenshot)
            print(f"Captura guardada: {args.screenshot} ({win.width()}x{win.height()})")
            app.quit()

        QTimer.singleShot(max(100, args.test_ms), snap)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
