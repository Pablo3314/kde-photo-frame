"""Tests del encuadre inteligente (detección de protagonismo/caras con fallback Pillow)."""

from __future__ import annotations

import unittest

from PIL import Image, ImageDraw

from backend.smartcrop import detect_focus_point, smart_crop_to_aspect


class SmartCropTests(unittest.TestCase):
    def test_focus_pulls_toward_detailed_subject_on_right(self) -> None:
        # Fondo liso a la izquierda y objeto muy detallado/saturado a la derecha.
        img = Image.new("RGB", (400, 200), (220, 220, 220))
        draw = ImageDraw.Draw(img)
        for x in range(280, 380, 6):
            for y in range(40, 160, 6):
                draw.rectangle((x, y, x + 3, y + 3), fill=(210, 40, 40))
        fx, fy = detect_focus_point(img)
        self.assertGreater(fx, 0.65)
        self.assertTrue(0.0 <= fy <= 1.0)

    def test_smart_crop_to_square_preserves_right_subject(self) -> None:
        img = Image.new("RGB", (400, 200), (220, 220, 220))
        draw = ImageDraw.Draw(img)
        for x in range(290, 380, 6):
            for y in range(50, 150, 6):
                draw.rectangle((x, y, x + 3, y + 3), fill=(220, 50, 50))
        cropped = smart_crop_to_aspect(img, 1.0)
        self.assertEqual(cropped.size, (200, 200))
        # El centro del recorte debe contener el sujeto rojo de la derecha.
        r, g, b = cropped.getpixel((150, 100))
        self.assertGreater(r, g + 80)

    def test_smart_crop_keeps_portrait_and_never_expands(self) -> None:
        img = Image.new("RGB", (200, 400), (30, 60, 90))
        cropped = smart_crop_to_aspect(img, 1.0)
        self.assertEqual(cropped.size, (200, 200))

    def test_smart_crop_noop_when_aspect_already_matches(self) -> None:
        img = Image.new("RGB", (300, 300), (10, 20, 30))
        self.assertEqual(smart_crop_to_aspect(img, 1.0).size, (300, 300))
