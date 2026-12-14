#!/usr/bin/env python3
"""Generate the placeholder knight (sprite sheets + json), an icon, and three
tiny, quiet sound effects into ./assets.

    python tools/make_placeholder_art.py            # sprite sheets (default)
    python tools/make_placeholder_art.py --frames   # folders of numbered PNGs
    python tools/make_placeholder_art.py --out D:/x # somewhere else

The knight is drawn pixel by pixel on a 32x40 canvas: a rounded steel helm
with a dark visor slit and two warm eyes, a dusk-blue cloak, a rose plume.
A 1px outline is added automatically around everything.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import struct
import sys
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QTransform  # noqa: E402

W, H = 32, 40   # canvas; the knight is ~31 px tall and stands on the bottom row
G = 8           # headroom above the knight (hops, plume)

PALETTE = {
    "o": (27, 30, 41),     # outline
    "h": (138, 148, 166),  # helm steel
    "H": (190, 199, 212),  # helm highlight
    "s": (98, 107, 125),   # helm shadow
    "v": (34, 38, 52),     # visor slit
    "e": (255, 226, 150),  # eye glow
    "E": (255, 248, 222),  # eye core
    "d": (128, 112, 84),   # closed eye
    "c": (62, 78, 112),    # cloak
    "C": (86, 104, 144),   # cloak light
    "k": (43, 54, 82),     # cloak shadow
    "g": (196, 164, 92),   # clasp
    "p": (160, 82, 90),    # plume
    "P": (200, 120, 124),  # plume light
    "l": (78, 82, 100),    # boots
}
HELM = set("hHsveEd")
CLOAK = set("cCkg")


class Canvas:
    def __init__(self) -> None:
        self.px: dict[tuple[int, int], str] = {}

    def put(self, x: int, y: int, c: str) -> None:
        if 0 <= x < W and 0 <= y < H:
            self.px[(x, y)] = c

    def rect(self, x0: int, y0: int, x1: int, y1: int, c: str) -> None:
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                self.put(x, y, c)

    def neck_shadow(self) -> None:
        """Darken cloak pixels right under the helm, so the head reads as
        sitting *on* the shoulders."""
        for (x, y), c in list(self.px.items()):
            if c in HELM and self.px.get((x, y + 1)) in CLOAK:
                self.px[(x, y + 1)] = "k"

    def outline(self) -> None:
        edge = set()
        for x, y in self.px:
            for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if n not in self.px:
                    edge.add(n)
        for x, y in edge:
            self.put(x, y, "o")

    def image(self) -> QImage:
        img = QImage(W, H, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        for (x, y), c in self.px.items():
            img.setPixelColor(x, y, QColor(*PALETTE[c]))
        return img


# --------------------------------------------------------------------------
# Body parts
# --------------------------------------------------------------------------
PLUMES = {  # absolute coords for a helm centred at (15.5, 12.5); 'P' = light
    "normal": [(15, 5, "p"), (16, 5, "p"), (15, 4, "p"), (14, 4, "p"), (14, 3, "P"),
               (13, 3, "P"), (12, 3, "P"), (11, 4, "p"), (10, 4, "p"), (10, 5, "p"), (9, 6, "p")],
    "droop": [(15, 5, "p"), (16, 5, "p"), (14, 5, "P"), (13, 5, "P"), (12, 5, "p"),
              (11, 6, "p"), (10, 7, "p"), (10, 8, "p")],
    "up": [(15, 5, "p"), (16, 5, "p"), (15, 4, "p"), (16, 4, "P"), (15, 3, "P"),
           (14, 2, "p"), (13, 2, "p"), (12, 3, "p")],
}


def _legs(c: Canvas, kind: str, top: int, foot: int, sway: int) -> None:
    """Boots from just under the cloak (top) down to `foot`."""
    spec = {  # (x of left boot, lifted?), (x of right boot, lifted?)
        "stand": ((13, 0), (17, 0)),
        "walk0": ((12, 0), (18, 0)),
        "walk1": ((14, 1), (17, 0)),
        "walk3": ((13, 0), (16, 1)),
        "dangle": ((13, 0), (17, 0)),   # longer, because the cloak is pulled up
        "tuck": ((13, 0), (17, 0)),
    }.get(kind)
    if spec is None:
        return
    for x, lift in spec:
        bottom = foot - lift
        if kind == "tuck":
            bottom = top + 1
        c.rect(x + sway, top, x + 1 + sway, bottom, "l")


def _cloak(c: Canvas, top: int, bot: int, spread: int, hem: int, shoulders: int) -> None:
    rows = bot - top + 1
    for i, y in enumerate(range(top, bot + 1)):
        t = i / max(1, rows - 1)
        half = 5 + round(t * 2) + (spread if t > 0.5 else 0) + (shoulders if i < 3 else 0)
        shift = hem if t > 0.6 else 0
        x0, x1 = 16 - half + shift, 15 + half + shift
        for x in range(x0, x1 + 1):
            col = "c"
            if x == x0 + 1 and 0 < i < rows - 1:
                col = "C"
            if x >= x1 - 1 or y == bot:
                col = "k"
            c.put(x, y, col)
    c.put(15, top + 1, "g")  # clasp just under the chin
    c.put(16, top + 1, "g")
    if rows > 5:  # one soft fold
        c.put(18 + hem, bot - 1, "k")
        c.put(18 + hem, bot - 2, "k")


def _head(c: Canvas, dx: int, dy: int, eyes: str, plume: str) -> None:
    cx, cy, r = 15.5 + dx, 12.5 + dy, 7.2
    for px, py, col in PLUMES.get(plume, PLUMES["normal"]):
        c.put(px + dx, py + dy, col)
    for y in range(math.floor(cy - r), math.ceil(cy + r) + 1):
        for x in range(math.floor(cx - r), math.ceil(cx + r) + 1):
            ex, ey = x - cx, y - cy
            if ex * ex + ey * ey > r * r:
                continue
            col = "h"
            if ex * 0.6 + ey * 0.8 > r * 0.55:
                col = "s"
            if (ex + 3.0) ** 2 + (ey + 3.2) ** 2 <= 3.2:
                col = "H"
            c.put(x, y, col)
    # visor slit: three rows, rounded ends
    vy = 11 + dy
    for row, half in ((0, 3.5), (1, 4.5), (2, 3.5)):
        for x in range(math.ceil(cx - half), math.floor(cx + half) + 1):
            c.put(x, vy + row, "v")
    # eyes
    lx, rx = 12 + dx, 18 + dx
    if eyes in ("open", "left", "right", "wide"):
        shift = {"left": -1, "right": 1}.get(eyes, 0)
        height = 3 if eyes == "wide" else 2
        for ex0 in (lx + shift, rx + shift):
            c.rect(ex0, vy, ex0 + 1, vy + height - 1, "e")
            c.put(ex0, vy, "E")
    elif eyes == "half":
        for ex0 in (lx, rx):
            c.rect(ex0, vy + 1, ex0 + 1, vy + 1, "e")
    elif eyes == "closed":
        for ex0 in (lx, rx):
            c.rect(ex0, vy + 1, ex0 + 1, vy + 1, "d")
    elif eyes == "happy":  # little arches: ^ ^
        for ex0 in (lx - 1, rx - 1):
            c.put(ex0, vy + 1, "e")
            c.put(ex0 + 1, vy, "e")
            c.put(ex0 + 2, vy, "e")
            c.put(ex0 + 3, vy + 1, "e")


def knight(*, head=(0, 0), body=0, eyes="open", legs="stand", plume="normal",
           spread=0, hem=0, lift=0, shoulders=0, sway=0, boots_front=False) -> QImage:
    """One frame. head=(dx, dy) moves the helm; body moves the cloak down;
    lift raises the whole knight (hops)."""
    c = Canvas()
    oy = G - lift
    cloak_top = 19 + body + oy
    cloak_bot = 27 + body + oy
    foot = 30 + oy
    _legs(c, legs, cloak_bot + 1, foot, sway)
    _cloak(c, cloak_top, cloak_bot, spread, hem + sway, shoulders)
    if boots_front:  # sitting: boot tips peek out under the cloak
        c.rect(11, cloak_bot, 13, cloak_bot, "l")
        c.rect(18, cloak_bot, 20, cloak_bot, "l")
    _head(c, head[0], head[1] + oy, eyes, plume)
    c.neck_shadow()
    c.outline()
    return c.image()


def mirror(img: QImage) -> QImage:
    return img.transformed(QTransform().scale(-1, 1))


# --------------------------------------------------------------------------
# Animations: name -> (frames, meta)
# --------------------------------------------------------------------------
def animations() -> dict[str, tuple[list[QImage], dict]]:
    sit = dict(body=3, legs="none", boots_front=True)
    look_right = [knight(eyes="right"), knight(eyes="right", head=(1, 0))]
    anims = {
        # gentle breathing: settle, rise, fill the shoulders, rise
        "idle": ([knight(head=(0, 1)), knight(), knight(shoulders=1), knight()],
                 {"frame_ms": [1300, 260, 1100, 260], "loop": True}),
        "blink": ([knight(eyes="half"), knight(eyes="closed"), knight(eyes="half")],
                  {"frame_ms": [50, 90, 50], "loop": False}),
        "look_right": (look_right, {"frame_ms": [110, 1500], "loop": False}),
        "look_left": ([mirror(f) for f in look_right], {"frame_ms": [110, 1500], "loop": False}),
        "sit": ([knight(head=(0, 1), body=1), knight(head=(0, 2), body=2),
                 knight(head=(0, 3), **sit), knight(head=(0, 4), **sit)],
                {"frame_ms": [120, 120, 1600, 1400], "loop": True, "loop_from": 2}),
        "sleep": ([knight(head=(1, 5), eyes="closed", plume="droop", **sit),
                   knight(head=(1, 6), eyes="closed", plume="droop", **sit)],
                  {"frame_ms": [1700, 1700], "loop": True}),
        "walk": ([knight(eyes="right", legs="walk0"),
                  knight(eyes="right", legs="walk1", head=(0, -1), body=-1, hem=-1),
                  knight(eyes="right", legs="walk0"),
                  knight(eyes="right", legs="walk3", head=(0, -1), body=-1, hem=-1)],
                 {"fps": 6, "loop": True}),
        "react": ([knight(head=(0, 1), body=1, eyes="happy"),
                   knight(lift=3, eyes="happy", plume="up"),
                   knight(lift=4, eyes="happy", plume="up"),
                   knight(lift=2, eyes="happy"),
                   knight(head=(0, 1), body=1, eyes="happy"),
                   knight(eyes="happy")],
                  {"frame_ms": [90, 80, 140, 80, 90, 450], "loop": False}),
        "special": ([knight(),  # a small, polite bow
                     knight(head=(0, 2), eyes="closed"),
                     knight(head=(0, 3), body=1, eyes="closed", plume="droop"),
                     knight(head=(0, 2), eyes="closed"),
                     knight(eyes="happy")],
                    {"frame_ms": [120, 140, 700, 140, 600], "loop": False}),
        "drag": ([knight(body=-1, legs="dangle", eyes="half", spread=-1, sway=-1),
                  knight(body=-1, legs="dangle", eyes="half", spread=-1, sway=1)],
                 {"frame_ms": [300, 300], "loop": True}),
        "fall": ([knight(legs="tuck", eyes="wide", plume="up", spread=1),
                  knight(legs="tuck", eyes="wide", plume="up", spread=2)],
                 {"frame_ms": [90, 90], "loop": True}),
        "land": ([knight(head=(0, 2), body=1, spread=1, eyes="closed"),
                  knight(head=(0, 1), eyes="half"),
                  knight()],
                 {"frame_ms": [110, 150, 220], "loop": False}),
    }
    return anims


# --------------------------------------------------------------------------
# Sounds: short, soft sine tones (16-bit mono WAV)
# --------------------------------------------------------------------------
def _tone(parts, seconds, rate=22050):
    n = int(seconds * rate)
    out = []
    for i in range(n):
        t = i / rate
        v = 0.0
        for freq, amp, start, decay in parts:
            if t >= start:
                tt = t - start
                attack = min(1.0, tt / 0.006)
                v += amp * attack * math.exp(-tt / decay) * math.sin(2 * math.pi * freq * tt)
        out.append(max(-1.0, min(1.0, v)))
    fade = int(0.01 * rate)  # avoid clicks at the end
    for i in range(fade):
        out[-1 - i] *= i / fade
    return out, rate


def write_wav(path: Path, samples, rate) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(s * 32767)) for s in samples))


SOUNDS = {  # (freq, amplitude, start s, decay s)
    "react": ([(880, 0.07, 0.0, 0.05), (1175, 0.06, 0.07, 0.06)], 0.25),
    "land": ([(150, 0.10, 0.0, 0.05), (95, 0.06, 0.0, 0.07)], 0.2),
    "chime": ([(660, 0.06, 0.0, 0.5), (990, 0.035, 0.0, 0.35), (1320, 0.02, 0.18, 0.4)], 1.4),
}


# --------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parent.parent / "assets")
    ap.add_argument("--frames", action="store_true", help="write numbered frame folders instead of sheets")
    args = ap.parse_args(argv)

    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841 (plugins need it)
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)

    for name, (frames, meta) in animations().items():
        # remove any previous version in the other layout
        for stale in (out / f"{name}.png", out / f"{name}.json"):
            stale.unlink(missing_ok=True)
        shutil.rmtree(out / name, ignore_errors=True)

        if args.frames:
            folder = out / name
            folder.mkdir()
            for i, f in enumerate(frames):
                f.save(str(folder / f"{name}_{i}.png"))
            (folder / f"{name}.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
        else:
            sheet = QImage(W * len(frames), H, QImage.Format.Format_ARGB32)
            sheet.fill(Qt.GlobalColor.transparent)
            p = QPainter(sheet)
            for i, f in enumerate(frames):
                p.drawImage(i * W, 0, f)
            p.end()
            sheet.save(str(out / f"{name}.png"))
            full = {"frame_width": W, "frame_height": H, "frames": len(frames), **meta}
            (out / f"{name}.json").write_text(json.dumps(full, indent=2) + "\n", encoding="utf-8")
        print(f"  {name:<11} {len(frames)} frames")

    # icon (crisp, whole-number upscale of idle frame 0)
    idle0 = animations()["idle"][0][1]
    box = (6, G + 1, 20, 31)  # roughly the knight's bounds
    crop = idle0.copy(*box)
    k = 64 // max(crop.width(), crop.height())
    big = crop.scaled(crop.width() * k, crop.height() * k, Qt.AspectRatioMode.IgnoreAspectRatio,
                      Qt.TransformationMode.FastTransformation)
    icon = QImage(64, 64, QImage.Format.Format_ARGB32)
    icon.fill(Qt.GlobalColor.transparent)
    p = QPainter(icon)
    p.drawImage((64 - big.width()) // 2, (64 - big.height()) // 2, big)
    p.end()
    icon.save(str(out / "icon.png"))
    if not icon.save(str(out / "icon.ico")):
        print("  (could not write icon.ico: Qt's ICO plugin is missing; the .exe will use a default icon)")

    snd = out / "sounds"
    snd.mkdir(exist_ok=True)
    for name, (parts, seconds) in SOUNDS.items():
        samples, rate = _tone(parts, seconds)
        write_wav(snd / f"{name}.wav", samples, rate)
    print(f"Wrote placeholder art and sounds to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
