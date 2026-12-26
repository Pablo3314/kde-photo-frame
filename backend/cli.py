"""Interfaz de línea de comandos: ``photoframe <comando>``."""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import webbrowser
from typing import Any

from . import APP_NAME, __version__
from .config import ConfigError
from .providers.google_web import GoogleWebError
from .providers.shared_album import SharedAlbumError, normalize_album_url
from .service import WEB_ALBUM_ID, PhotoFrameService, ServiceError
from .server import serve_forever


def _service() -> PhotoFrameService:
    try:
        return PhotoFrameService()
    except ConfigError as exc:
        print(f"Error de configuración: {exc}", file=sys.stderr)
        raise SystemExit(2)


def _fmt_time(ts: Any) -> str:
    if not ts:
        return "nunca"
    return time.strftime("%d/%m/%Y %H:%M", time.localtime(float(ts)))


def cmd_serve(args: argparse.Namespace) -> int:
    import threading
    import time

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    service = _service()

    def _update_loop() -> None:
        time.sleep(20)
        while True:
            try:
                cfg = service.config.data.get("updates", {})
                if cfg.get("auto_check", True):
                    service.check_updates(auto_apply_if_enabled=bool(cfg.get("auto_update", False)))
            except Exception:  # noqa: BLE001
                pass
            time.sleep(12 * 3600)

    threading.Thread(target=_update_loop, name="photoframe-update-check", daemon=True).start()
    try:
        serve_forever(service)
    except OSError as exc:
        print(f"No se pudo iniciar el servidor en el puerto {service.port}: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    service = _service()
    state = service.state()
    if args.json:
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return 0
    print(f"{APP_NAME} {state['version']}")
    print(f"  Fotos en la biblioteca: {state['photos']} "
          f"(álbumes compartidos: {state['shared_photos']}, Picker: {state['picker_photos']}, "
          f"modo web: {state.get('web_photos', 0)})")
    print(f"  Última sincronización: {_fmt_time(state['last_sync'])}")
    print(f"  Servicio: {state['backend_url']}")
    if state["sync"]["running"]:
        print("  Sincronización en curso…")
    albums = state["albums"]
    if albums:
        print("  Álbumes compartidos:")
        for album in albums:
            line = f"    - {album['title']}: {album['photo_count']} fotos · última sync {_fmt_time(album['last_sync'])}"
            if album.get("last_error"):
                line += f" · ERROR: {album['last_error']}"
            print(line)
            print(f"      {album['url']}")
            print(f"      id: {album['id']}")
    else:
        print("  Álbumes compartidos: ninguno")
    picker = state["picker"]
    print(
        "  Google Photos Picker: "
        + ("conectado" if picker["connected"] else ("credenciales guardadas, sin conectar" if picker["has_client"] else "sin configurar"))
        + f" · {picker['imported']} fotos importadas"
    )
    job = picker.get("job") or {}
    if job.get("state") not in (None, "idle"):
        print(f"    Trabajo Picker: {job.get('state')} · {job.get('message')}")
    web = state.get("web") or {}
    if web.get("connected"):
        account = f" ({web['account']})" if web.get("account") else ""
        line = (
            f"  Modo web: conectado{account} · {web.get('photo_count', 0)} fotos"
            f" · última sync {_fmt_time(web.get('last_sync'))}"
        )
        if web.get("last_error"):
            line += f" · ERROR: {web['last_error']}"
        print(line)
    else:
        print("  Modo web: sin iniciar sesión (photoframe web login)")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    service = _service()
    if args.album:
        target = args.album
        if target in ("web", WEB_ALBUM_ID):
            try:
                info = service.sync_web()
            except (GoogleWebError, ServiceError) as exc:
                print(f"Error al sincronizar el modo web: {exc}", file=sys.stderr)
                return 1
            print(f"{info['title']}: {info['photos']} fotos ({'completo' if info['complete'] else 'incompleto'})")
            if info.get("warning"):
                print(f"  Aviso: {info['warning']}")
            return 0
        # Permitimos pasar el id o la URL del álbum.
        albums = service.config.data["albums"]
        for album in albums:
            if album.get("url") == target or service._album_id_for(album["url"]) == target:
                target = album["id"]
                break
        try:
            result = service.sync_album(target)
        except SharedAlbumError as exc:
            print(f"Error al sincronizar el álbum: {exc}", file=sys.stderr)
            return 1
        except ServiceError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print(f"{result['title']}: {result['photos']} fotos ({'completo' if result['complete'] else 'incompleto'})")
        if result.get("warning"):
            print(f"  Aviso: {result['warning']}")
        return 0
    result = service.sync_all()
    for aid, info in result["albums"].items():
        print(f"OK  {info['title']}: {info['photos']} fotos · +{info['added']} nuevas, {info['removed']} eliminadas")
        if info.get("warning"):
            print(f"    Aviso: {info['warning']}")
    for aid, error in result["errors"].items():
        print(f"ERROR {aid}: {error}", file=sys.stderr)
    print(f"Total en la biblioteca: {result['photos']} fotos")
    return 0 if result["ok"] else 1


def cmd_albums(args: argparse.Namespace) -> int:
    service = _service()
    if args.albums_command == "list":
        albums = service.list_albums()
        if not albums:
            print("No hay álbumes compartidos configurados.")
            return 0
        for album in albums:
            print(f"{album['id']}  {album['title']}  ({album['photo_count']} fotos)")
            print(f"    {album['url']}")
            if album.get("last_error"):
                print(f"    ERROR: {album['last_error']}")
        return 0
    if args.albums_command == "add":
        try:
            normalized = normalize_album_url(args.url)
        except SharedAlbumError as exc:
            print(exc, file=sys.stderr)
            return 1
        try:
            album = service.add_album(args.url, start_sync=False)
        except ServiceError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print(f"Álbum añadido: {normalized}")
        print("Leyendo el álbum…")
        try:
            info = service.sync_album(album["id"])
        except SharedAlbumError as exc:
            print(f"No se pudo leer el álbum: {exc}", file=sys.stderr)
            print("El álbum queda añadido; vuelve a intentarlo con: photoframe sync", file=sys.stderr)
            return 1
        print(f"«{info['title']}»: {info['photos']} fotos importadas ({'completo' if info['complete'] else 'incompleto'}).")
        if info.get("warning"):
            print(f"Aviso: {info['warning']}")
        return 0
    if args.albums_command == "remove":
        try:
            result = service.remove_album(args.album_id)
        except ServiceError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print(f"Álbum eliminado ({result['photos_removed']} fotos quitadas de la biblioteca).")
        return 0
    if args.albums_command == "sync":
        return cmd_sync(argparse.Namespace(album=args.album_id))
    return 1


def cmd_picker(args: argparse.Namespace) -> int:
    service = _service()
    sub = args.picker_command
    if sub == "start":
        try:
            job = service.start_picker_job()
        except ServiceError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print("Sigue las instrucciones. Se abrirá el navegador para autorizar y elegir fotos.")
        last = None
        try:
            while True:
                job = service.picker_job()
                key = (job.get("state"), job.get("message"), job.get("imported"), job.get("total"))
                if key != last:
                    line = f"[{job.get('state')}] {job.get('message')}"
                    if job.get("total"):
                        line += f" ({job.get('imported', 0)}/{job.get('total')})"
                    print(line, flush=True)
                    if job.get("state") == "awaiting_oauth" and job.get("auth_url"):
                        print(f"  Abre esta URL si no se abrió el navegador:\n  {job['auth_url']}", flush=True)
                    if job.get("state") == "awaiting_pick" and job.get("picker_url"):
                        print(f"  Selector de Google Fotos:\n  {job['picker_url']}", flush=True)
                    last = key
                if job.get("state") in ("done", "error", "idle"):
                    return 0 if job.get("state") == "done" else 1
                time.sleep(0.7)
        except KeyboardInterrupt:
            print("\nCancelando…")
            service.cancel_picker_job()
            time.sleep(1.5)
            print(service.picker_job().get("message"))
            return 130
    if sub == "status":
        overview = service.picker_overview()
        print(json.dumps(overview, ensure_ascii=False, indent=2))
        return 0
    if sub == "disconnect":
        try:
            overview = service.disconnect_picker()
        except ServiceError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print("Desconectado de Google Fotos." if not overview["connected"] else "No se pudo desconectar.")
        return 0
    if sub == "clear":
        try:
            result = service.clear_picker_photos()
        except ServiceError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print(f"Se borraron {result['removed']} fotos importadas con Picker.")
        return 0
    return 1


def _server_available(service: PhotoFrameService) -> bool:
    import requests

    try:
        requests.get(service.base_url + "/healthz", timeout=1.5).raise_for_status()
        return True
    except Exception:
        return False


def cmd_web(args: argparse.Namespace) -> int:
    import requests

    service = _service()
    sub = args.web_command
    if sub == "status":
        overview = service.web_overview()
        if args.json:
            print(json.dumps(overview, ensure_ascii=False, indent=2))
            return 0
        if overview["connected"]:
            account = f" ({overview['account']})" if overview.get("account") else ""
            print(f"Modo web: conectado{account}")
            print(f"  Fotos en la biblioteca: {overview['photo_count']}")
            print(f"  Última sincronización: {_fmt_time(overview.get('last_sync'))}")
            if overview.get("syncing"):
                progress = overview.get("progress") or {}
                print(
                    f"  Sincronizando… {progress.get('found', 0)} fotos"
                    f" ({progress.get('pages', 0)} páginas)"
                )
            if overview.get("warning"):
                print(f"  Aviso: {overview['warning']}")
            if overview.get("last_error"):
                print(f"  ERROR: {overview['last_error']}")
        else:
            print("Modo web: sin iniciar sesión (usa: photoframe web login)")
        return 0

    if sub == "login":
        if not _server_available(service):
            print(
                "El servicio local no está respondiendo en " + service.base_url + "\n"
                "Inícialo con:  systemctl --user start photoframe\n"
                "o, en primer plano:  photoframe serve",
                file=sys.stderr,
            )
            return 1
        try:
            response = requests.post(service.base_url + "/api/web/login", json={}, timeout=10)
            data = response.json()
        except Exception as exc:
            print(f"No se pudo abrir la ventana de inicio de sesión: {exc}", file=sys.stderr)
            return 1
        if response.status_code >= 400:
            print(data.get("error") or f"HTTP {response.status_code}", file=sys.stderr)
            return 1
        if data.get("already_open"):
            print("La ventana de inicio de sesión ya está abierta.")
        else:
            print("Se abrió la ventana para iniciar sesión en Google Fotos.")
            print("Cuando veas tus fotos, pulsa «Guardar sesión y cerrar».")
        return 0

    if sub == "sync":
        if _server_available(service):
            try:
                response = requests.post(service.base_url + "/api/web/sync", json={}, timeout=10)
                data = response.json()
            except Exception as exc:
                print(f"No se pudo iniciar la sincronización: {exc}", file=sys.stderr)
                return 1
            if response.status_code >= 400:
                print(data.get("error") or f"HTTP {response.status_code}", file=sys.stderr)
                return 1
            last = None
            while True:
                try:
                    overview = requests.get(service.base_url + "/api/web/status", timeout=10).json()
                except Exception as exc:
                    print(f"Se perdió la conexión con el servicio: {exc}", file=sys.stderr)
                    return 1
                if overview.get("syncing"):
                    progress = overview.get("progress") or {}
                    line = (
                        f"Sincronizando… {progress.get('found', 0)} fotos"
                        f" ({progress.get('pages', 0)} páginas)"
                    )
                    if line != last:
                        print(line, flush=True)
                        last = line
                    time.sleep(0.7)
                    continue
                if overview.get("last_error"):
                    print(f"Error: {overview['last_error']}", file=sys.stderr)
                    return 1
                print(f"Modo web sincronizado: {overview.get('photo_count', 0)} fotos.")
                if overview.get("warning"):
                    print(f"Aviso: {overview['warning']}")
                return 0
        try:
            info = service.sync_web()
        except (GoogleWebError, ServiceError) as exc:
            print(f"Error al sincronizar el modo web: {exc}", file=sys.stderr)
            return 1
        print(f"{info['title']}: {info['photos']} fotos ({'completo' if info['complete'] else 'incompleto'})")
        if info.get("warning"):
            print(f"Aviso: {info['warning']}")
        return 0

    if sub == "disconnect":
        try:
            if _server_available(service):
                response = requests.post(service.base_url + "/api/web/disconnect", json={}, timeout=20)
                data = response.json()
                if response.status_code >= 400:
                    print(data.get("error") or f"HTTP {response.status_code}", file=sys.stderr)
                    return 1
                result = data
            else:
                result = service.disconnect_web()
        except Exception as exc:
            print(f"No se pudo cerrar la sesión web: {exc}", file=sys.stderr)
            return 1
        print(f"Sesión web cerrada. Se quitaron {result.get('photos_removed', 0)} fotos del modo web.")
        return 0
    return 1


def _parse_value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


def cmd_config(args: argparse.Namespace) -> int:
    service = _service()
    if args.config_command == "show":
        print(json.dumps(service.public_config(), ensure_ascii=False, indent=2))
        return 0
    if args.config_command == "set":
        parts = args.key.split(".")
        if len(parts) < 2:
            print("Usa una clave con sección, p. ej.: appearance.slide_interval 30", file=sys.stderr)
            return 1
        value = _parse_value(args.value)
        patch: Any = value
        for part in reversed(parts[1:]):
            patch = {part: patch}
        patch = {parts[0]: patch}
        try:
            config = service.update_config(patch)
        except ServiceError as exc:
            print(exc.message, file=sys.stderr)
            return 1
        print("Configuración actualizada.")
        print(json.dumps(config, ensure_ascii=False, indent=2))
        return 0
    return 1


def cmd_weather(args: argparse.Namespace) -> int:
    service = _service()
    print(json.dumps(service.get_weather(force=args.force), ensure_ascii=False, indent=2))
    return 0


def cmd_frame(args: argparse.Namespace) -> int:
    service = _service()
    try:
        result = service.open_frame(fullscreen=not args.windowed)
    except ServiceError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    print("Marco abierto" + (f" (pid {result['pid']})" if result.get("pid") else ""))
    return 0


def cmd_setup(args: argparse.Namespace) -> int:
    import requests

    service = _service()
    url = service.base_url + "/"
    try:
        requests.get(service.base_url + "/healthz", timeout=1.5).raise_for_status()
    except Exception:
        print(
            "El servicio local no está respondiendo en " + service.base_url + "\n"
            "Inícialo con:  systemctl --user start photoframe\n"
            "o, en primer plano:  photoframe serve",
            file=sys.stderr,
        )
        return 1
    print(f"Abriendo el asistente: {url}")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="photoframe", description=f"{APP_NAME} · backend local para KDE Plasma")
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("serve", help="Ejecuta el servicio HTTP local (normalmente lo gestiona systemd)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("status", help="Muestra el estado de la biblioteca y de los álbumes")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("sync", help="Sincroniza todos los álbumes compartidos (o uno indicado)")
    p.add_argument("album", nargs="?", help="ID o URL del álbum")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("albums", help="Gestiona álbumes compartidos")
    psub = p.add_subparsers(dest="albums_command", required=True)
    a = psub.add_parser("list", help="Lista los álbumes")
    a.set_defaults(func=cmd_albums)
    a = psub.add_parser("add", help="Añade un álbum compartido por enlace y lo sincroniza")
    a.add_argument("url")
    a.set_defaults(func=cmd_albums)
    a = psub.add_parser("remove", help="Elimina un álbum")
    a.add_argument("album_id")
    a.set_defaults(func=cmd_albums)
    a = psub.add_parser("sync", help="Sincroniza un álbum")
    a.add_argument("album_id")
    a.set_defaults(func=cmd_albums)

    p = sub.add_parser("picker", help="Google Photos Picker API (selección oficial de fotos)")
    psub = p.add_subparsers(dest="picker_command", required=True)
    a = psub.add_parser("start", help="Abre el flujo OAuth + selector de Google Fotos e importa lo elegido")
    a.set_defaults(func=cmd_picker)
    a = psub.add_parser("status", help="Muestra el estado de la conexión y del último trabajo")
    a.set_defaults(func=cmd_picker)
    a = psub.add_parser("disconnect", help="Borra las credenciales OAuth guardadas")
    a.set_defaults(func=cmd_picker)
    a = psub.add_parser("clear", help="Borra las fotos importadas con Picker")
    a.set_defaults(func=cmd_picker)

    p = sub.add_parser("web", help="Modo web: toda la biblioteca con solo iniciar sesión en Google Fotos")
    psub = p.add_subparsers(dest="web_command", required=True)
    a = psub.add_parser("status", help="Muestra el estado de la sesión web y de la biblioteca")
    a.add_argument("--json", action="store_true")
    a.set_defaults(func=cmd_web)
    a = psub.add_parser("login", help="Abre la ventana QWebEngine para iniciar sesión en Google Fotos")
    a.set_defaults(func=cmd_web)
    a = psub.add_parser("sync", help="Vuelve a leer toda la biblioteca de Google Fotos")
    a.set_defaults(func=cmd_web)
    a = psub.add_parser("disconnect", help="Borra la sesión web y sus fotos de la biblioteca local")
    a.set_defaults(func=cmd_web)

    p = sub.add_parser("config", help="Consulta o modifica la configuración")
    psub = p.add_subparsers(dest="config_command", required=True)
    a = psub.add_parser("show", help="Muestra la configuración (sin secretos)")
    a.set_defaults(func=cmd_config)
    a = psub.add_parser("set", help="Cambia un valor: photoframe config set appearance.slide_interval 30")
    a.add_argument("key")
    a.add_argument("value")
    a.set_defaults(func=cmd_config)

    p = sub.add_parser("weather", help="Consulta el clima actual configurado")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_weather)

    p = sub.add_parser("frame", help="Abre el marco a pantalla completa")
    p.add_argument("--windowed", action="store_true", help="Abre el marco en una ventana")
    p.set_defaults(func=cmd_frame)

    p = sub.add_parser("setup", help="Abre el asistente de configuración en el navegador")
    p.set_defaults(func=cmd_setup)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
