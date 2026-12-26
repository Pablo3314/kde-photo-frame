"""Encuadre inteligente: detección de caras (OpenCV opcional) y saliencia (Pillow).

No añade dependencias obligatorias: si ``opencv-python`` está instalado usa
detección de caras frontales ponderada por tamaño y densidad; si no, calcula
un mapa de protagonismo combinando nitidez/bordes, saturación y tonos de piel
con Pillow puro.
"""

from __future__ import annotations

import math
from typing import Any

from PIL import Image, ImageFilter

# Caches ligeros del clasificador de OpenCV (si existe).
_CV2_TRIED = False
_CV2_CASCADE: Any = None


def _get_face_cascade() -> Any:
    global _CV2_TRIED, _CV2_CASCADE
    if _CV2_TRIED:
        return _CV2_CASCADE
    _CV2_TRIED = True
    try:
        import cv2  # type: ignore[import-not-found]

        xml = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        cascade = cv2.CascadeClassifier(xml)
        if not cascade.empty():
            _CV2_CASCADE = (cv2, cascade)
    except Exception:  # noqa: BLE001 - OpenCV es completamente opcional
        _CV2_CASCADE = None
    return _CV2_CASCADE


def _detect_faces_focus(img: Image.Image) -> tuple[float, float] | None:
    """Devuelve (fx, fy) en [0, 1] centrado en la mayor densidad de caras o la más cercana."""
    loaded = _get_face_cascade()
    if loaded is None:
        return None
    cv2, cascade = loaded
    try:
        import numpy as np  # type: ignore[import-not-found]

        w, h = img.size
        scale = min(1.0, 640.0 / max(1, max(w, h)))
        tw = max(32, int(round(w * scale)))
        th = max(32, int(round(h * scale)))
        gray_img = img.convert("L").resize((tw, th), Image.Resampling.BILINEAR)
        arr = np.array(gray_img)
        faces = cascade.detectMultiScale(
            arr,
            scaleFactor=1.1,
            minNeighbors=4,
            minSize=(max(18, int(min(tw, th) * 0.06)), max(18, int(min(tw, th) * 0.06))),
        )
        if len(faces) == 0:
            return None

        items: list[tuple[float, float, float]] = []
        for (x, y, fw, fh) in faces:
            cx = (float(x) + float(fw) * 0.5) / tw
            cy = (float(y) + float(fh) * 0.5) / th
            area = (float(fw) * float(fh)) / max(1.0, float(tw * th))
            items.append((cx, cy, area))

        # Si hay una cara claramente dominante y grande, priorizarla ligeramente;
        # si hay varias caras juntas, el bono de densidad agrupa el encuadre.
        scores: list[float] = []
        for i, (cx, cy, area) in enumerate(items):
            density = 0.0
            for j, (ox, oy, oarea) in enumerate(items):
                if i == j:
                    continue
                dist = math.hypot(cx - ox, cy - oy)
                if dist < 0.40:
                    density += oarea * (1.0 - dist / 0.40)
            # Bono leve al tercio superior central (retratos naturales).
            vertical_prior = 1.15 if 0.18 <= cy <= 0.58 else 0.95
            scores.append((area * 1.4 + density * 1.8) * vertical_prior)

        best_idx = max(range(len(scores)), key=lambda i: scores[i])
        bx, by, _ = items[best_idx]

        # Centroide ponderado de las caras cercanas a la ganadora (para grupos).
        sum_w = 0.0
        sum_x = 0.0
        sum_y = 0.0
        for (cx, cy, area), sc in zip(items, scores):
            if math.hypot(cx - bx, cy - by) <= 0.42:
                weight = max(area, sc)
                sum_w += weight
                sum_x += cx * weight
                sum_y += cy * weight
        if sum_w <= 0:
            return (bx, by)
        return (max(0.0, min(1.0, sum_x / sum_w)), max(0.0, min(1.0, sum_y / sum_w)))
    except Exception:  # noqa: BLE001
        return None


def _detect_saliency_focus(img: Image.Image) -> tuple[float, float]:
    """Calcula un punto focal combinando bordes (nitidez), saturación y tonos de piel."""
    w, h = img.size
    scale = min(1.0, 96.0 / max(1, max(w, h)))
    tw = max(16, int(round(w * scale)))
    th = max(16, int(round(h * scale)))
    thumb = img.convert("RGB").resize((tw, th), Image.Resampling.BILINEAR)

    edges = thumb.convert("L").filter(ImageFilter.FIND_EDGES).load()
    ycbcr = thumb.convert("YCbCr").load()
    hsv = thumb.convert("HSV").load()

    total_w = 0.0
    sum_x = 0.0
    sum_y = 0.0

    # Ignoramos un margen mínimo de 2 px porque FIND_EDGES marca los bordes del lienzo.
    x0, x1 = (2, tw - 2) if tw > 6 else (0, tw)
    y0, y1 = (2, th - 2) if th > 6 else (0, th)

    for y in range(y0, y1):
        ny = (y + 0.5) / th
        # Prior muy suave hacia el centro-alto (cabezas / sujetos principales).
        cy_bias = math.exp(-((ny - 0.42) ** 2) / 0.18)
        for x in range(x0, x1):
            nx = (x + 0.5) / tw
            cx_bias = math.exp(-((nx - 0.50) ** 2) / 0.22)
            edge_v = float(edges[x, y]) / 255.0
            sat_v = float(hsv[x, y][1]) / 255.0
            lum, cb, cr = ycbcr[x, y]
            skin = 0.0
            if 40 <= lum <= 240 and 77 <= cb <= 127 and 133 <= cr <= 173:
                skin = 0.65

            weight = (edge_v * 1.4 + sat_v * 0.45 + skin) * (0.55 + 0.45 * cx_bias * cy_bias)
            if weight > 0.02:
                total_w += weight
                sum_x += nx * weight
                sum_y += ny * weight

    if total_w <= 0.0:
        return (0.5, 0.42)
    return (max(0.0, min(1.0, sum_x / total_w)), max(0.0, min(1.0, sum_y / total_w)))


def detect_focus_point(img: Image.Image) -> tuple[float, float]:
    """Devuelve el punto de interés (fx, fy) en [0, 1]."""
    face_focus = _detect_faces_focus(img)
    if face_focus is not None:
        return face_focus
    return _detect_saliency_focus(img)


def smart_crop_to_aspect(img: Image.Image, target_aspect: float) -> Image.Image:
    """Recorta la imagen a ``target_aspect`` centrando en caras o protagonismo.

    Nunca añade bordes negros: el recorte queda siempre dentro de la foto original.
    """
    if not (0.2 <= target_aspect <= 5.0):
        return img
    w, h = img.size
    if w <= 1 or h <= 1:
        return img
    src_aspect = w / h
    if abs(src_aspect - target_aspect) / max(src_aspect, target_aspect) <= 0.03:
        return img

    fx, fy = detect_focus_point(img)
    if src_aspect > target_aspect:
        # Foto más ancha que el marco: recortamos a izquierda/derecha.
        new_w = max(1, min(w, int(round(h * target_aspect))))
        left = int(round(fx * w - new_w * 0.5))
        left = max(0, min(w - new_w, left))
        return img.crop((left, 0, left + new_w, h))

    # Foto más alta que el marco: recortamos arriba/abajo.
    new_h = max(1, min(h, int(round(w / target_aspect))))
    top = int(round(fy * h - new_h * 0.5))
    top = max(0, min(h - new_h, top))
    return img.crop((0, top, w, top + new_h))
