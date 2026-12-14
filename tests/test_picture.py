"""Tests for tools/make_pet_from_picture.py (runs offscreen, no window).

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QPen  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

import make_pet_from_picture as mpp  # noqa: E402
from sprites import OPTIONAL, REQUIRED, SpriteLibrary  # noqa: E402


def white_background_drawing() -> QImage:
    """A line drawing on white: a WHITE round face inside a black outline
    (the case a naive 'delete white' would ruin), two dark eyes, a cloak."""
    img = QImage(200, 280, QImage.Format.Format_ARGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor(10, 10, 12), 5))
    p.setBrush(QColor(50, 60, 90))
    p.drawRect(QRectF(60, 150, 80, 110))           # cloak
    p.setBrush(QColor(250, 250, 250))
    p.drawEllipse(QRectF(40, 30, 120, 120))        # face, white like the background
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(10, 10, 12))
    p.drawEllipse(QRectF(68, 70, 22, 30))          # eyes
    p.drawEllipse(QRectF(110, 70, 22, 30))
    p.end()
    return img


def pixel_art_x4() -> tuple[QImage, set]:
    """A 10x12 hard-edged sprite exported at 4x."""
    small = QImage(10, 12, QImage.Format.Format_ARGB32)
    small.fill(Qt.GlobalColor.transparent)
    colours = [QColor(20, 20, 30), QColor(200, 80, 60), QColor(240, 210, 120)]
    for y in range(12):
        for x in range(10):
            if 1 <= x <= 8:
                small.setPixelColor(x, y, colours[0] if x in (1, 8) or y in (0, 11) else colours[1 + (y > 5)])
    big = small.scaled(40, 48, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
    return big, {c.getRgb()[:3] for c in colours}


class PictureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qk-pic-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_line_drawing_becomes_a_complete_crisp_set(self):
        r = mpp.make_pet(white_background_drawing())
        self.assertTrue(any("removed a plain background" in n for n in r.notes))
        self.assertEqual(set(r.anims), set(REQUIRED) | set(OPTIONAL))  # eyes found -> blink too
        for name, (frames, meta) in r.anims.items():
            for f in frames:
                self.assertEqual((f.w, f.h), (r.frame_w, r.frame_h), name)
                self.assertTrue(set(f.px[3::4]) <= {0, 255}, f"{name}: soft alpha")
        idle0 = r.anims["idle"][0][0]
        x0, y0, x1, y1 = idle0.bounds()
        self.assertEqual(y1, idle0.h - 1, "feet must stand on the bottom row")
        self.assertLessEqual(y1 - y0 + 1, 32)
        # the white face survived the white background: its middle is opaque and light
        cx, face_y = (x0 + x1) // 2, y0 + (y1 - y0) // 5
        self.assertEqual(idle0.a(cx, face_y), 255)
        self.assertGreater(mpp.lum(idle0.rgb(cx, face_y)), 180)

    def test_closed_eyes_differ_and_blink_is_built(self):
        r = mpp.make_pet(white_background_drawing())
        open_, closed = r.anims["idle"][0][0], r.anims["sleep"][0][0]
        dark = lambda sp: sum(1 for i in range(0, len(sp.px), 4)  # noqa: E731
                              if sp.px[i + 3] and mpp.lum(sp.px[i:i + 3]) < 90)
        self.assertLess(dark(r.anims["blink"][0][1]), dark(open_))  # closed eyes: less dark ink
        self.assertLess(dark(closed), dark(open_) + 4)

    def test_no_eyes_still_writes_a_complete_set(self):
        r = mpp.make_pet(white_background_drawing(), eyes=False)
        # a still "blink", so art beside the .exe never borrows the bundled one
        self.assertEqual(set(r.anims), set(REQUIRED) | set(OPTIONAL))
        (still,), _ = r.anims["blink"]
        self.assertEqual(still.px, r.anims["idle"][0][0].px)

    def test_pixel_art_is_kept_pixel_for_pixel(self):
        img, colours = pixel_art_x4()
        r = mpp.make_pet(img)
        self.assertTrue(any("exported at x4" in n for n in r.notes), r.notes)
        idle0 = r.anims["idle"][0][0]
        x0, y0, x1, y1 = idle0.bounds()
        self.assertEqual((x1 - x0 + 1, y1 - y0 + 1), (8, 12))  # true size, outline already dark
        used = {idle0.rgb(x, y) for y in range(idle0.h) for x in range(idle0.w) if idle0.a(x, y)}
        self.assertTrue(used <= colours, used - colours)  # no resampling, no new colours

    def test_files_backup_and_regenerate(self):
        out = self.tmp / "assets"
        (out / "sounds").mkdir(parents=True)
        (out / "sounds" / "react.wav").write_bytes(b"RIFF")
        (out / "idle.png").write_bytes(b"old art")
        r = mpp.make_pet(white_background_drawing())

        backup = mpp.prepare_out(out)
        self.assertEqual(backup, self.tmp / "assets_backup")
        self.assertEqual((backup / "idle.png").read_bytes(), b"old art")
        self.assertTrue((out / "sounds" / "react.wav").is_file())  # sounds carried over
        mpp.write_art(out, r, Path("face.png"), {"height": 32})
        self.assertTrue((out / mpp.MARKER).is_file() and (out / "preview.png").is_file())
        self.assertTrue((out / "icon.png").is_file())

        # it loads in the pet with nothing missing
        lib = SpriteLibrary([out])
        self.assertEqual(lib.fallbacks, {})
        self.assertLessEqual(lib.character_box().height(), 32)
        meta = json.loads((out / "react.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["frames"], len(r.anims["react"][0]))

        # running again over its own art: replaced in place, no second backup
        self.assertIsNone(mpp.prepare_out(out))
        mpp.write_art(out, r, Path("face.png"), {"height": 32})
        self.assertFalse((self.tmp / "assets_backup_2").exists())

    def test_transparent_input_keeps_its_background_handling(self):
        img = QImage(120, 160, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setBrush(QColor(230, 140, 60))
        p.drawEllipse(10, 20, 100, 130)
        p.end()
        r = mpp.make_pet(img, faces="right")
        self.assertTrue(any("already transparent" in n for n in r.notes))
        self.assertIn("walk_left", r.anims)

    def test_empty_picture_is_a_clear_error(self):
        img = QImage(50, 50, QImage.Format.Format_ARGB32)
        img.fill(QColor("white"))
        with self.assertRaises(ValueError):
            mpp.make_pet(img)


if __name__ == "__main__":
    unittest.main()
