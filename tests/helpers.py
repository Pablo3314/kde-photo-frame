"""Utilidades compartidas por las pruebas (sin dependencias externas de test)."""

from __future__ import annotations

import io
import json
import tempfile
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlsplit

import requests
from PIL import Image

from backend.paths import Paths
from backend.service import PhotoFrameService


class FakeResponse:
    """Imita lo justo de ``requests.Response`` que usa el proyecto."""

    def __init__(
        self,
        status_code: int = 200,
        *,
        json_data: Any = None,
        content: bytes | None = None,
        text: str | None = None,
        headers: dict[str, str] | None = None,
        url: str = "",
    ):
        self.status_code = status_code
        self.headers: dict[str, str] = dict(headers or {})
        self.url = url
        if json_data is not None:
            content = json.dumps(json_data).encode("utf-8")
            self.headers.setdefault("Content-Type", "application/json")
        if content is None:
            content = (text or "").encode("utf-8")
            self.headers.setdefault("Content-Type", "text/plain; charset=utf-8")
        if text is None:
            text = content.decode("utf-8", errors="replace")
        self.content = content
        self.text = text

    def json(self) -> Any:
        return json.loads(self.content.decode("utf-8"))

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code} para {self.url}", response=self)


class FakeSession:
    """Sesión falsa con rutas por (método, subcadena o función).

    El manejador puede ser:
      - un ``FakeResponse`` o una excepción (se lanza),
      - una lista de ellos (se consumen en orden, el último se repite),
      - una función ``(url, **kwargs) -> FakeResponse | Exception``.
    """

    def __init__(self):
        self.headers: dict[str, str] = {}
        self.routes: list[tuple[str, Any, Any]] = []
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def add(self, method: str, matcher: Any, handler: Any) -> "FakeSession":
        # La ruta más reciente tiene prioridad (permite sobreescribir una anterior).
        self.routes.insert(0, (method.upper(), matcher, handler))
        return self

    def _resolve(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append((method.upper(), url, kwargs))
        for route_method, matcher, handler in self.routes:
            if route_method != method.upper():
                continue
            if isinstance(matcher, str):
                if matcher not in url:
                    continue
            elif callable(matcher):
                if not matcher(url):
                    continue
            if isinstance(handler, list):
                current = handler.pop(0) if len(handler) > 1 else handler[0]
            else:
                current = handler
            if callable(current) and not isinstance(current, BaseException):
                current = current(url, **kwargs)
            if isinstance(current, BaseException):
                raise current
            return current
        return FakeResponse(404, text="sin ruta falsa: " + url)

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        return self._resolve("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        return self._resolve("POST", url, **kwargs)

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        return self._resolve(method, url, **kwargs)

    def count(self, method: str, needle: str = "") -> int:
        return sum(1 for m, u, _ in self.calls if m == method.upper() and needle in u)


# ---------------------------------------------------------------- imágenes
def image_bytes(width: int = 800, height: int = 600, fmt: str = "JPEG", color=(40, 120, 200)) -> bytes:
    img = Image.new("RGB", (width, height), color)
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def solid_png(path: Path, width: int = 800, height: int = 600, color=(200, 80, 40)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (width, height), color).save(path, "PNG")
    return path


def image_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as img:
        return img.size


# ------------------------------------------------------- álbum compartido
ALBUM_KEY = "ALBUMKEY_123"
AUTH_KEY = "AUTHKEY_456"
SHARE_URL = "https://photos.google.com/share/" + ALBUM_KEY + "?key=" + AUTH_KEY


def album_item(
    raw_id: str,
    *,
    url: str = "https://lh3.googleusercontent.com/pw/PHOTO",
    width: int = 1920,
    height: int = 1080,
    ts: int = 1_700_000_000_000,
    video: bool = False,
) -> list[Any]:
    raw: list[Any] = [raw_id, [url + "=w1920-h1080-k-no", width, height], ts, None, None]
    if video:
        raw.append({"76647426": [1500]})
    return raw


def album_html(
    items: list[Any] | None = None,
    *,
    title: str = "Vacaciones",
    og_title: str = "Vacaciones · 1 ene 2020 – 2 feb 2023 📸",
    include_keys: bool = True,
    af_data: bool = True,
    album_key: str = ALBUM_KEY,
    auth_key: str = AUTH_KEY,
) -> str:
    parts = [
        "<!DOCTYPE html><html><head>",
        f"<title>{title} - Google Photos</title>",
        f'<meta property="og:title" content="{og_title}">',
        "</head><body>",
    ]
    if af_data and items is not None:
        blob = json.dumps([[items]], ensure_ascii=False)
        parts.append(
            "<script>AF_initDataCallback({key: 'ds:1', hash: '1', data:" + blob + ", sideChannel: {}});</script>"
        )
    if include_keys:
        parts.append(
            '<script>var cfg = {snAcKc: null, request:["'
            + album_key
            + '",null,null,"'
            + auth_key
            + '"]};</script>'
        )
    parts.append("</body></html>")
    return "".join(parts)


def batch_response(
    raw_items: list[Any],
    next_token: str | None = None,
    *,
    title: str = "Vacaciones",
    dates: list[Any] | None = None,
    cover: str | None = "https://lh3.googleusercontent.com/pw/COVER=w800-h600",
) -> FakeResponse:
    meta = [None, title, dates if dates is not None else [1_600_000_000_000, 1_700_000_000_000], None]
    meta.append([cover] if cover else None)
    inner = json.dumps([None, raw_items, next_token, meta], ensure_ascii=False)
    entry = ["wrb.fr", "snAcKc", inner, None, None, None, "generic"]
    body = ")]}'\n\n" + json.dumps([entry]) + "\n"
    return FakeResponse(200, text=body, headers={"Content-Type": "application/json"})


def album_session(
    pages: list[list[Any]],
    *,
    page_url: str = SHARE_URL,
    html: str | None = None,
    tokens: list[str | None] | None = None,
    title: str = "Vacaciones",
) -> FakeSession:
    """Sesión falsa que sirve un álbum compartido paginado."""
    session = FakeSession()
    if html is None:
        html = album_html(pages[0] if pages else [], title=title)
    session.add("GET", "photos.", FakeResponse(200, text=html, url=page_url, headers={"Content-Type": "text/html"}))
    count = len(pages)
    if tokens is None:
        tokens = [f"tok{i + 1}" if i < count - 1 else None for i in range(count)]
    responses = [batch_response(page, tokens[i], title=title) for i, page in enumerate(pages)]
    if responses:
        session.add("POST", "batchexecute", responses)
    return session


# ------------------------------------------------------------- servicio
class TempEnv:
    """Directorio temporal con Paths aislados."""

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="photoframe-test-")
        self.root = Path(self._tmp.name)
        self.paths = Paths(self.root / "config", self.root / "data")
        self.paths.ensure()

    def cleanup(self) -> None:
        self._tmp.cleanup()


def make_service(session: Any = None, frame_launcher: Callable[[list[str]], Any] | None = None, **kwargs: Any) -> tuple[PhotoFrameService, TempEnv]:
    env = TempEnv()
    service = PhotoFrameService(
        env.paths,
        session=session,
        frame_launcher=frame_launcher,
        opener=kwargs.pop("opener", lambda url: None),
        **kwargs,
    )
    return service, env


def wait_until(predicate: Callable[[], bool], timeout: float = 5.0, interval: float = 0.02) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


def query_param(url: str, name: str) -> str:
    from urllib.parse import parse_qs

    return (parse_qs(urlsplit(url).query).get(name) or [""])[0]


def quote_form(value: str) -> str:
    return quote(value, safe="")
