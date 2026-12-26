#!/usr/bin/env python3
"""Ventana a pantalla completa (o ventana normal) del Marco de Fotos.

Carga el mismo FrameView.qml que usa el widget de Plasma y lo muestra con
PySide6/QtQuick. Pensado para lanzarse desde el servicio local
(``POST /api/frame/open``) o con ``photoframe frame``.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QTimer, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QIcon  # noqa: E402
from PySide6.QtQuick import QQuickView  # noqa: E402

QML_FILE = ROOT / "plasmoid" / "contents" / "ui" / "FrameView.qml"
ICON_FILE = ROOT / "assets" / "photoframe.svg"
DEFAULT_BACKEND = "http://127.0.0.1:8765"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="photoframe-frame", description="Marco de Fotos a pantalla completa"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fullscreen", action="store_true", help="Abrir a pantalla completa (por defecto)")
    mode.add_argument("--windowed", action="store_true", help="Abrir en una ventana normal")
    parser.add_argument("--backend-url", default=os.environ.get("PHOTOFRAME_BACKEND_URL", DEFAULT_BACKEND))
    parser.add_argument("--width", type=int, default=1280, help="Ancho de la ventana en modo ventana")
    parser.add_argument("--height", type=int, default=800, help="Alto de la ventana en modo ventana")
    parser.add_argument("--screenshot", metavar="RUTA", help="Guardar una captura de la ventana y salir")
    parser.add_argument(
        "--test-ms",
        type=int,
        default=4500,
        help="Espera antes de la captura (o antes de cerrar si se usa --quit-after)",
    )
    parser.add_argument("--quit-after", action="store_true", help="Cerrar automáticamente tras --test-ms")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not QML_FILE.is_file():
        print(f"No se encontró la interfaz QML: {QML_FILE}", file=sys.stderr)
        return 1

    QGuiApplication.setApplicationName("photoframe")
    QGuiApplication.setApplicationDisplayName("Marco de Fotos")
    QGuiApplication.setOrganizationName("PhotoFrame")
    try:
        QGuiApplication.setDesktopFileName("photoframe")
    except Exception:
        pass

    app = QGuiApplication(sys.argv[:1])
    app.setApplicationDisplayName("Marco de Fotos")
    if ICON_FILE.is_file():
        app.setWindowIcon(QIcon(str(ICON_FILE)))

    view = QQuickView()
    view.setTitle("Marco de Fotos")
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.setColor(Qt.black)
    # Las propiedades iniciales deben estar antes de crear el objeto QML: en
    # Component.onCompleted la vista ya lanza la primera petición al servicio.
    view.setInitialProperties({"backendUrl": args.backend_url, "hostWindow": True})
    view.setSource(QUrl.fromLocalFile(str(QML_FILE)))
    if view.status() == QQuickView.Error:
        for error in view.errors():
            print(f"Error QML: {error.toString()}", file=sys.stderr)
        return 1

    root = view.rootObject()

    state = {"fullscreen": not args.windowed}

    def apply_mode() -> None:
        if state["fullscreen"]:
            view.showFullScreen()
        else:
            view.resize(max(320, args.width), max(200, args.height))
            view.showNormal()

    def toggle_fullscreen() -> None:
        state["fullscreen"] = not state["fullscreen"]
        apply_mode()
        root.setProperty("active", True)
        root.forceActiveFocus()

    def quit_now() -> None:
        view.close()
        app.quit()

    root.fullscreenToggleRequested.connect(toggle_fullscreen)
    root.quitRequested.connect(quit_now)

    def take_screenshot() -> None:
        image = view.grabWindow()
        target = Path(args.screenshot).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        if image.isNull() or not image.save(str(target)):
            print("No se pudo guardar la captura", file=sys.stderr)
        else:
            print(f"Captura guardada: {target} ({image.width()}x{image.height()})")
        quit_now()

    apply_mode()
    view.requestActivate()
    QTimer.singleShot(150, lambda: root.forceActiveFocus())

    if args.screenshot:
        QTimer.singleShot(max(300, args.test_ms), take_screenshot)
    elif args.quit_after:
        QTimer.singleShot(max(300, args.test_ms), quit_now)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
