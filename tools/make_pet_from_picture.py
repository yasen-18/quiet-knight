#!/usr/bin/env python3
"""Turn one picture of a character into a complete set of pet animations.

    python tools/make_pet_from_picture.py my_character.png
    python tools/make_pet_from_picture.py drawing.jpg --height 48
    python tools/make_pet_from_picture.py side_view.png --faces right

What it does, in order:
  1. Removes a plain background (white or any flat colour that touches the
     edges), unless the picture already has a transparent background.
  2. Crops to the character and shrinks it to pixel-art size. The default is
     32 px tall, which makes Small / Medium / Large come out at exactly
     x2 / x3 / x4 (64 / 96 / 128 px).
  3. Reduces the colours and adds a 1 px dark outline, so it reads on any
     wallpaper.
  4. Builds every animation from that one pose by moving whole pixels:
     breathing, looking around, sitting, sleeping, a waddle, a hop, a twirl,
     dangling, falling and landing. If it can find the eyes (dark spots
     surrounded by something lighter) it also makes them blink and close
     for sleep.

The art goes into my_assets/, which the pet uses instead of the default
knight in assets/ (that one is never touched; delete my_assets to get it
back). Running the tool again just replaces the art it made. If my_assets
holds art from somewhere else, that is moved to my_assets_backup first.
A preview.png next to the new art shows every frame.

Restart the pet afterwards (right-click > Quit, then run.bat) to see it.
Formats: PNG, JPG, WebP, BMP, GIF (first frame), TIFF.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from collections import Counter, deque
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter  # noqa: E402

from sprites import OPTIONAL, REQUIRED  # noqa: E402

MARKER = "made_from_picture.json"
OUTLINE = (22, 20, 30)
WORK_MAX = 1024  # big photos are shrunk to this first: background removal runs in pure Python


# --------------------------------------------------------------------------
# A tiny RGBA pixel buffer (row-major, 4 bytes per pixel, straight alpha)
# --------------------------------------------------------------------------
@dataclass
class Sprite:
    w: int
    h: int
    px: bytearray = field(repr=False)

    @classmethod
    def blank(cls, w: int, h: int) -> "Sprite":
        return cls(w, h, bytearray(w * h * 4))

    @classmethod
    def from_qimage(cls, img: QImage) -> "Sprite":
        img = img.convertToFormat(QImage.Format.Format_RGBA8888)
        w, h, bpl = img.width(), img.height(), img.bytesPerLine()
        raw = bytes(img.constBits())
        if bpl == w * 4:
            return cls(w, h, bytearray(raw[: w * h * 4]))
        return cls(w, h, bytearray(b"".join(raw[y * bpl: y * bpl + w * 4] for y in range(h))))

    def to_qimage(self) -> QImage:
        data = bytes(self.px)
        return QImage(data, self.w, self.h, self.w * 4, QImage.Format.Format_RGBA8888).copy()

    def copy(self) -> "Sprite":
        return Sprite(self.w, self.h, bytearray(self.px))

    def a(self, x: int, y: int) -> int:
        return self.px[(y * self.w + x) * 4 + 3]

    def rgb(self, x: int, y: int) -> tuple[int, int, int]:
        i = (y * self.w + x) * 4
        return self.px[i], self.px[i + 1], self.px[i + 2]

    def put(self, x: int, y: int, rgb, a: int = 255) -> None:
        i = (y * self.w + x) * 4
        self.px[i:i + 4] = bytes((*rgb, a))

    def sub(self, x0: int, y0: int, w: int, h: int) -> "Sprite":
        out = Sprite.blank(w, h)
        for y in range(h):
            s = ((y0 + y) * self.w + x0) * 4
            out.px[y * w * 4:(y + 1) * w * 4] = self.px[s:s + w * 4]
        return out

    def bounds(self, min_alpha: int = 1) -> tuple[int, int, int, int] | None:
        """(x0, y0, x1, y1) inclusive, of pixels with alpha >= min_alpha."""
        xs, ys = [], []
        for y in range(self.h):
            row = self.px[y * self.w * 4:(y + 1) * self.w * 4]
            hits = [x for x in range(self.w) if row[x * 4 + 3] >= min_alpha]
            if hits:
                xs += (hits[0], hits[-1])
                ys.append(y)
        return (min(xs), ys[0], max(xs), ys[-1]) if ys else None


def lum(rgb) -> float:
    return 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]


N4 = ((1, 0), (-1, 0), (0, 1), (0, -1))
N8 = N4 + ((1, 1), (1, -1), (-1, 1), (-1, -1))


# --------------------------------------------------------------------------
# 1. Background
# --------------------------------------------------------------------------
def has_transparency(sp: Sprite) -> bool:
    see_through = sum(1 for i in range(3, len(sp.px), 4) if sp.px[i] < 200)
    return see_through > 0.005 * sp.w * sp.h


def remove_background(sp: Sprite, tolerance: int) -> tuple[Sprite, str]:
    """Flood-fill the background in from the edges and make it transparent.
    Only colour that is *connected to the border* goes, so a white face
    inside a dark outline stays even on a white background."""
    w, h, px = sp.w, sp.h, sp.px
    border = ([(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)]
              + [(0, y) for y in range(1, h - 1)] + [(w - 1, y) for y in range(1, h - 1)])
    buckets = Counter()
    for x, y in border:
        r, g, b = sp.rgb(x, y)
        buckets[(r >> 4, g >> 4, b >> 4)] += 1
    (key, count), = buckets.most_common(1)
    same = [sp.rgb(x, y) for x, y in border if tuple(c >> 4 for c in sp.rgb(x, y)) == key]
    bg = tuple(sum(c[k] for c in same) // len(same) for k in range(3))
    note = f"removed a plain background, rgb{bg}"
    if count < 0.3 * len(border):
        note += " (the edges aren't one plain colour: if it looks wrong, cut the character out first)"

    out = sp.copy()
    o = out.px
    seen = bytearray(w * h)
    queue = deque(y * w + x for x, y in border)
    while queue:
        idx = queue.popleft()
        if seen[idx]:
            continue
        seen[idx] = 1
        i = idx * 4
        if max(abs(o[i] - bg[0]), abs(o[i + 1] - bg[1]), abs(o[i + 2] - bg[2])) > tolerance:
            continue  # a line or the character itself: the fill stops here
        o[i + 3] = 0
        x, y = idx % w, idx // w
        if x > 0: queue.append(idx - 1)
        if x < w - 1: queue.append(idx + 1)
        if y > 0: queue.append(idx - w)
        if y < h - 1: queue.append(idx + w)
    return out, note


# --------------------------------------------------------------------------
# 2-3. Shrink, colours, outline
# --------------------------------------------------------------------------
def shrink(sp: Sprite, height: int) -> Sprite:
    """Area-average down to `height` rows (in premultiplied colour, so the
    removed background can't bleed into the edges), then make every pixel
    either fully opaque or fully clear."""
    if sp.h > height:
        width = max(1, round(sp.w * height / sp.h))
        img = sp.to_qimage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        img = img.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
        sp = Sprite.from_qimage(img)  # back to straight alpha
    else:
        sp = sp.copy()
    for i in range(3, len(sp.px), 4):
        sp.px[i] = 255 if sp.px[i] >= 128 else 0
    return sp


def looks_like_pixel_art(sp: Sprite) -> bool:
    """Hard-edged alpha and only a handful of colours: someone's pixel art,
    which must never be resampled (that smears it)."""
    opaque = [i for i in range(0, len(sp.px), 4) if sp.px[i + 3] >= 16]
    if not opaque:
        return False
    soft = sum(1 for i in opaque if sp.px[i + 3] < 240)
    colours = {bytes(sp.px[i:i + 3]) for i in opaque}
    return soft <= 0.01 * len(opaque) and len(colours) <= 64


def block_size(sp: Sprite) -> int:
    """If pixel art was exported scaled up (each art pixel an f x f block),
    return f, so it can be stepped back down without any blurring."""
    for f in range(8, 1, -1):
        if sp.w % f or sp.h % f:
            continue
        if all(sp.px[((y // f * f) * sp.w + x // f * f) * 4:((y // f * f) * sp.w + x // f * f) * 4 + 4]
               == sp.px[(y * sp.w + x) * 4:(y * sp.w + x) * 4 + 4]
               for y in range(sp.h) for x in range(sp.w)):
            return f
    return 1


def every_nth(sp: Sprite, f: int) -> Sprite:
    out = Sprite.blank(sp.w // f, sp.h // f)
    for y in range(out.h):
        for x in range(out.w):
            s = ((y * f) * sp.w + x * f) * 4
            out.px[(y * out.w + x) * 4:(y * out.w + x) * 4 + 4] = sp.px[s:s + 4]
    return out


def reduce_colors(sp: Sprite, n: int) -> int:
    """Median-cut the opaque pixels down to n colours. Returns colours used."""
    idx = [i for i in range(0, len(sp.px), 4) if sp.px[i + 3]]
    cols = [(sp.px[i], sp.px[i + 1], sp.px[i + 2]) for i in idx]
    if n <= 0 or len(set(cols)) <= n:
        return len(set(cols))
    boxes = [cols]
    while len(boxes) < n:
        best, best_range, best_ch = -1, 0, 0
        for bi, box in enumerate(boxes):
            for ch in range(3):
                vals = [c[ch] for c in box]
                if max(vals) - min(vals) > best_range:
                    best, best_range, best_ch = bi, max(vals) - min(vals), ch
        if best < 0:
            break
        box = sorted(boxes.pop(best), key=lambda c: c[best_ch])
        boxes += [box[: len(box) // 2], box[len(box) // 2:]]
    palette = [tuple(round(sum(c[k] for c in b) / len(b)) for k in range(3)) for b in boxes if b]
    nearest: dict = {}
    for i, c in zip(idx, cols):
        if c not in nearest:  # weighted distance: the eye is most sensitive to green
            nearest[c] = min(palette, key=lambda p: 2 * (p[0] - c[0]) ** 2 + 4 * (p[1] - c[1]) ** 2
                             + 3 * (p[2] - c[2]) ** 2)
        sp.px[i:i + 3] = bytes(nearest[c])
    return len(palette)


def add_outline(sp: Sprite, color=OUTLINE) -> tuple[Sprite, int]:
    """A 1 px dark ring around the silhouette, but only beside edge pixels
    that aren't dark already: a drawing's own black outline (or dark boots,
    a dark cloak) isn't doubled up, while a white face shrunk from a line
    drawing - whose thin ink got averaged into grey - gets a crisp edge.
    Returns the new sprite and how many ring pixels were added."""
    out = Sprite.blank(sp.w + 2, sp.h + 2)
    for y in range(sp.h):
        out.px[((y + 1) * out.w + 1) * 4:((y + 1) * out.w + 1 + sp.w) * 4] = sp.px[y * sp.w * 4:(y + 1) * sp.w * 4]

    def light(x, y):
        return 0 <= x < out.w and 0 <= y < out.h and out.a(x, y) and lum(out.rgb(x, y)) >= 70

    ring = [(x, y) for y in range(out.h) for x in range(out.w)
            if not out.a(x, y) and any(light(x + dx, y + dy) for dx, dy in N4)]
    for x, y in ring:
        out.put(x, y, color)
    box = out.bounds()  # drop the padding again where nothing was added
    return out.sub(box[0], box[1], box[2] - box[0] + 1, box[3] - box[1] + 1), len(ring)


# --------------------------------------------------------------------------
# Eyes and neck
# --------------------------------------------------------------------------
def find_eyes(sp: Sprite) -> list[list[tuple[int, int]]]:
    """Eyes = small dark blobs entirely surrounded by lighter, opaque pixels,
    in the upper part of the figure. Dark clothing touches the outside edge,
    so it never qualifies. Returns 0, 1 or 2 blobs."""
    w, h = sp.w, sp.h

    def dark(x, y):
        return sp.a(x, y) and lum(sp.rgb(x, y)) < 90

    seen, found = set(), []
    for y0 in range(h):
        for x0 in range(w):
            if (x0, y0) in seen or not dark(x0, y0):
                continue
            blob, q = [], deque([(x0, y0)])
            seen.add((x0, y0))
            while q:
                x, y = q.popleft()
                blob.append((x, y))
                for dx, dy in N4:
                    n = (x + dx, y + dy)
                    if 0 <= n[0] < w and 0 <= n[1] < h and n not in seen and dark(*n):
                        seen.add(n)
                        q.append(n)
            members = set(blob)
            ring = {(x + dx, y + dy) for x, y in blob for dx, dy in N8} - members
            if any(not (0 <= rx < w and 0 <= ry < h) or not sp.a(rx, ry) for rx, ry in ring):
                continue  # touches the outside: part of the outline or clothing
            xs, ys = [p[0] for p in blob], [p[1] for p in blob]
            bw, bh = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
            if (len(blob) > max(2, 0.04 * w * h) or bw > 0.4 * w or sum(ys) / len(ys) > 0.7 * h
                    or bh < 2                         # a 1-row slit: a mouth or a line, and nothing to close
                    or len(blob) < 0.5 * bw * bh):    # hollow or stringy: an outline ring, not an eye
                continue
            # an eye sits in a lighter surface (a face, a mask): nearly
            # everything around it is clearly lighter, soft fringe included
            inside = sum(lum(sp.rgb(*p)) for p in blob) / len(blob)
            lighter = sum(1 for p in ring if lum(sp.rgb(*p)) >= inside + 50)
            if lighter >= 0.85 * len(ring):
                found.append(blob)
    if len(found) <= 1:
        return found

    def cy(b):
        return sum(p[1] for p in b) / len(b)
    pairs = [(abs(cy(a) - cy(b)) + 0.5 * abs(len(a) - len(b)), a, b)
             for i, a in enumerate(found) for b in found[i + 1:]]
    score, a, b = min(pairs, key=lambda t: t[0])
    return [a, b] if abs(cy(a) - cy(b)) <= max(2, 0.08 * h) else []


def eyes_variant(sp: Sprite, eyes, mode: str) -> Sprite:
    """mode 'half': top half of each eye lidded; 'closed': a thin line."""
    out = sp.copy()
    for blob in eyes:
        members = set(blob)
        ring = {(x + dx, y + dy) for x, y in blob for dx, dy in N8} - members
        lid = Counter(sp.rgb(*p) for p in ring).most_common(1)[0][0]
        inside = sum(lum(sp.rgb(*p)) for p in blob) / len(blob)
        # the soft grey fringe a shrunk eye leaves behind: paint it with the
        # lid too, or a closed eye keeps a ghost. Never real dark lines.
        fringe = [p for p in ring if inside + 50 <= lum(sp.rgb(*p)) <= lum(lid) - 30]
        top, bot = min(p[1] for p in blob), max(p[1] for p in blob)
        if mode == "closed":
            keep_row = top + round((bot - top) * 0.6)
            for x, y in blob + fringe:
                if y != keep_row:
                    out.put(x, y, lid)
        else:
            for x, y in blob + fringe:
                if y < top + (bot - top + 1) // 2:
                    out.put(x, y, lid)
    return out


def find_neck(sp: Sprite, eyes, override: float | None) -> int:
    """Row where the head ends: the narrowest row in the middle band (a neck,
    if there is one), and never through the eyes. Head = rows above it."""
    h = sp.h
    if override is not None:
        return max(2, min(h - 2, round(h * override)))
    rows = range(round(h * 0.35), max(round(h * 0.35) + 1, round(h * 0.75)))
    width = {y: sum(1 for x in range(sp.w) if sp.a(x, y)) for y in rows}
    neck = min(rows, key=lambda y: (width[y], abs(y - 0.55 * h)))
    if eyes:
        eye_bottom = max(p[1] for blob in eyes for p in blob)
        eye_top = min(p[1] for blob in eyes for p in blob)
        if eye_top <= neck <= eye_bottom + 1:
            neck = eye_bottom + 2
    return max(2, min(h - 2, neck))


# --------------------------------------------------------------------------
# 4. Poses: whole-pixel transforms of the single picture
# --------------------------------------------------------------------------
def render(src: Sprite, neck: int, cw: int, ch: int, *, gsx=1.0, bsx=1.0, bsy=1.0,
           lift=0, shear=0, shift=0, drop=0, look=0) -> Sprite:
    """Draw `src` standing on the bottom row of a cw x ch canvas, centred.

    The figure is two parts: the head (rows above `neck`) rides on top of the
    body, unscaled, so faces never get distorted; the body can be squashed or
    stretched (bsx, bsy). drop sinks the head into the body, look slides it
    sideways. gsx scales/mirrors everything horizontally (twirl, turning
    around), shear leans the figure (top moves, feet stay), shift moves it,
    lift raises it off the floor. Every output pixel is copied from exactly
    one source pixel (nearest neighbour), so it stays crisp pixel art."""
    bw, bh, spx = src.w, src.h, src.px
    hb = bh - neck
    body_h = max(1, round(hb * bsy))
    body_top = ch - body_h
    head_top = body_top - neck + drop
    fig_top = min(head_top, body_top)
    fig_h = max(1, ch - 1 - fig_top)
    cx, half = cw / 2, bw / 2
    out = Sprite.blank(cw, ch)
    opx = out.px
    for oy in range(ch):
        y = oy + lift
        if y < fig_top or y >= ch:
            continue
        off = round(shear * (ch - 1 - y) / fig_h) + shift
        in_head = head_top <= y < head_top + neck
        in_body = y >= body_top
        vh = y - head_top
        vb = neck + min(hb - 1, int((y - body_top + 0.5) / bsy)) if in_body else 0
        for ox in range(cw):
            j = -1
            if in_head:
                u = math.floor((ox - off - look + 0.5 - cx) / gsx + half)
                if 0 <= u < bw:
                    k = (vh * bw + u) * 4
                    if spx[k + 3]:
                        j = k
            if j < 0 and in_body:
                u = math.floor((ox - off + 0.5 - cx) / gsx / bsx + half)
                if 0 <= u < bw:
                    k = (vb * bw + u) * 4
                    if spx[k + 3]:
                        j = k
            if j >= 0:
                t = (oy * cw + ox) * 4
                opx[t:t + 4] = spx[j:j + 4]
    return out


def build_animations(base: Sprite, half: Sprite, closed: Sprite, neck: int, faces: str):
    """Every animation the pet knows, from one picture. Returns
    {name: (frames, meta)}; frames share one canvas size."""
    bw, bh = base.w, base.h
    cw, ch = bw * 3, bh * 2  # roomy; trimmed afterwards
    sw = 1 if bh < 40 else 2                    # one step of lean
    look_px = 1 if bw < 28 else 2
    hop = max(2, round(bh * 0.12))
    deep = 2 if bh >= 48 else 1

    def P(src=base, **kw):
        return render(src, neck, cw, ch, **kw)

    # Which way is "right"? Front-facing art is never mirrored, so anything
    # asymmetric (a sword, a scarf) stays on its own side.
    r = {"left": -1.0, "right": 1.0}.get(faces, 1.0)
    l = 1.0 if faces == "front" else -r

    anims = {
        "idle": ([P(), P(drop=1)] + ([P(drop=2), P(drop=1)] if deep == 2 else []),
                 {"frame_ms": [1200, 1400] if deep == 1 else [900, 260, 1100, 260], "loop": True}),
        "look_right": ([P(gsx=r, look=1), P(gsx=r, look=look_px)],
                       {"frame_ms": [90, 1500], "loop": False}),
        "look_left": ([P(gsx=l, look=-1), P(gsx=l, look=-look_px)],
                      {"frame_ms": [90, 1500], "loop": False}),
        "sit": ([P(bsy=0.9, bsx=1.04), P(bsy=0.8, bsx=1.08),
                 P(half, bsy=0.8, bsx=1.08), P(half, bsy=0.8, bsx=1.08, drop=1)],
                {"frame_ms": [110, 110, 1700, 1500], "loop": True, "loop_from": 2}),
        "sleep": ([P(closed, bsy=0.78, bsx=1.1, shear=sw), P(closed, bsy=0.78, bsx=1.1, shear=sw, drop=1)],
                  {"frame_ms": [1700, 1700], "loop": True}),
        "react": ([P(closed, bsy=0.85, bsx=1.08), P(bsy=1.1, bsx=0.95, lift=1), P(lift=hop),
                   P(lift=max(1, hop // 2)), P(bsy=0.9, bsx=1.05), P()],
                  {"frame_ms": [80, 70, 170, 70, 90, 380], "loop": False}),
        "special": ([P(gsx=s, lift=lift) for s, lift in
                     ((1, 0), (.6, 0), (.2, 1), (-.6, 1), (-1, 1), (-1, 1), (-.6, 1), (-.2, 1), (.6, 0), (1, 0))],
                    {"frame_ms": [80, 70, 70, 70, 80, 450, 70, 70, 70, 300], "loop": False}),
        "drag": ([P(bsy=1.08, bsx=0.95, shear=sw, shift=-sw), P(bsy=1.08, bsx=0.95, shear=-sw, shift=sw)],
                 {"frame_ms": [320, 320], "loop": True}),
        "fall": ([P(bsy=1.08, bsx=0.95), P(bsy=1.12, bsx=0.92)],
                 {"frame_ms": [90, 90], "loop": True}),
        "land": ([P(closed, bsy=0.75, bsx=1.12), P(bsy=0.9, bsx=1.05), P()],
                 {"frame_ms": [100, 130, 220], "loop": False}),
    }
    if faces == "front":  # a side-to-side waddle, the same both ways
        waddle = [P(shear=sw), P(lift=1), P(shear=-sw), P(lift=1)]
        anims["walk"] = (waddle, {"frame_ms": [160] * 4, "loop": True})
        anims["walk_left"] = ([s.copy() for s in waddle], {"frame_ms": [160] * 4, "loop": True})
    else:  # lean into the direction of travel and bob
        for name, d in (("walk", r), ("walk_left", -r)):
            lean = sw if name == "walk" else -sw
            frames = [P(gsx=d, shear=lean), P(gsx=d, shear=lean, lift=1)] * 2
            anims[name] = (frames, {"frame_ms": [160] * 4, "loop": True})
    if half is not base:  # we found eyes: blink for real
        anims["blink"] = ([P(half), P(closed), P(half)], {"frame_ms": [50, 110, 60], "loop": False})
    else:  # still write one: art beside the .exe overrides the bundled set
        # animation by animation, and a missing blink would borrow another character's
        anims["blink"] = ([P()], {"frame_ms": [200], "loop": False})
    return trim(anims)


def trim(anims):
    """Crop all frames to the union of what's drawn, keeping the bottom row
    (the floor) and the horizontal centre exactly where they are."""
    frames = [f for fs, _ in anims.values() for f in fs]
    cw, ch = frames[0].w, frames[0].h
    min_x, max_x, min_y = cw, -1, ch
    for f in frames:
        b = f.bounds()
        if b:
            min_x, max_x, min_y = min(min_x, b[0]), max(max_x, b[2]), min(min_y, b[1])
    d = max(0, min(min_x, cw - 1 - max_x))
    return {name: ([f.sub(d, min_y, cw - 2 * d, ch - min_y) for f in fs], meta)
            for name, (fs, meta) in anims.items()}


# --------------------------------------------------------------------------
# The whole pipeline, minus files: picture in, animations out
# --------------------------------------------------------------------------
@dataclass
class Result:
    anims: dict
    frame_w: int
    frame_h: int
    notes: list[str]


def make_pet(img: QImage, height: int = 32, faces: str = "front", colors: int = 12,
             tolerance: int = 40, keep_background: bool = False, outline: bool = True,
             eyes: bool = True, neck: float | None = None) -> Result:
    notes: list[str] = []
    if max(img.width(), img.height()) > WORK_MAX:
        img = img.scaled(WORK_MAX, WORK_MAX, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    sp = Sprite.from_qimage(img)

    if keep_background:
        notes.append("background: kept as it is (--keep-background)")
    elif has_transparency(sp):
        notes.append("background: already transparent")
    else:
        sp, note = remove_background(sp, tolerance)
        notes.append("background: " + note)

    box = sp.bounds(min_alpha=16)
    if box is None:
        raise ValueError("nothing is left of the picture after removing its background. "
                         "Try --keep-background, or a lower --tolerance.")
    sp = sp.sub(box[0], box[1], box[2] - box[0] + 1, box[3] - box[1] + 1)

    inner = height - 2 if outline else height
    small = None
    if looks_like_pixel_art(sp):
        f = block_size(sp)
        art = every_nth(sp, f) if f > 1 else sp
        if art.h <= 2 * height:  # already pet-sized: keep every pixel and colour as drawn
            small = shrink(art, art.h)  # (just makes the alpha hard)
            notes.append(f"pixel art: kept as drawn, {small.w}x{small.h} px"
                         + (f" (it was exported at x{f}; used at its true size)" if f > 1 else ""))
    if small is None:
        small = shrink(sp, max(8, inner))
        used = reduce_colors(small, colors)
        notes.append(f"size: {small.w}x{small.h} px, {used} colours")
    base = small
    if outline:
        base, added = add_outline(small)
        notes.append(f"outline: added {added} dark edge pixels" if added else
                     "outline: its edge is already dark all round, nothing added")

    found = find_eyes(base) if eyes else []
    if found:
        notes.append(f"eyes: found {len(found)}, so it blinks and closes them to sleep")
        half, closed = eyes_variant(base, found, "half"), eyes_variant(base, found, "closed")
    else:
        notes.append("eyes: not found (or --no-eyes); it won't blink, everything else works")
        half = closed = base
    neck_row = find_neck(base, found, neck)
    notes.append(f"neck: row {neck_row} of {base.h} (the head moves above it, the body below)")

    anims = build_animations(base, half, closed, neck_row, faces)
    first = next(iter(anims.values()))[0][0]
    return Result(anims, first.w, first.h, notes)


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------
ANIM_NAMES = tuple(REQUIRED) + tuple(OPTIONAL)


def prepare_out(out: Path) -> Path | None:
    """Make `out` ready for new art. Art this tool made earlier is simply
    replaced; anything else is moved to <out>_backup first (sounds copied
    back). Returns the backup folder, if one was made."""
    if (out / MARKER).is_file():
        for name in ANIM_NAMES:
            for f in (out / f"{name}.png", out / f"{name}.json"):
                f.unlink(missing_ok=True)
        for f in ("icon.png", "icon.ico", "preview.png", MARKER):
            (out / f).unlink(missing_ok=True)
        return None
    if out.is_dir() and any(out.iterdir()):
        n = 1
        backup = out.with_name(out.name + "_backup")
        while backup.exists():
            n += 1
            backup = out.with_name(f"{out.name}_backup_{n}")
        out.rename(backup)
        out.mkdir()
        if (backup / "sounds").is_dir():
            shutil.copytree(backup / "sounds", out / "sounds")
        return backup
    out.mkdir(parents=True, exist_ok=True)
    return None


def write_art(out: Path, result: Result, picture: Path, options: dict) -> None:
    fw, fh = result.frame_w, result.frame_h
    for name, (frames, meta) in result.anims.items():
        sheet = QImage(fw * len(frames), fh, QImage.Format.Format_ARGB32)
        sheet.fill(Qt.GlobalColor.transparent)
        p = QPainter(sheet)
        for i, f in enumerate(frames):
            p.drawImage(i * fw, 0, f.to_qimage())
        p.end()
        sheet.save(str(out / f"{name}.png"))
        full = {"frame_width": fw, "frame_height": fh, "frames": len(frames), **meta}
        (out / f"{name}.json").write_text(json.dumps(full, indent=2) + "\n", encoding="utf-8")

    # icon: idle frame 0, cropped, scaled up by a whole number (or shrunk to fit)
    idle0 = result.anims["idle"][0][0]
    x0, y0, x1, y1 = idle0.bounds()
    crop = idle0.sub(x0, y0, x1 - x0 + 1, y1 - y0 + 1).to_qimage()
    k = 64 // max(crop.width(), crop.height())
    big = (crop.scaled(crop.width() * k, crop.height() * k, Qt.AspectRatioMode.IgnoreAspectRatio,
                       Qt.TransformationMode.FastTransformation) if k >= 1 else
           crop.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
    icon = QImage(64, 64, QImage.Format.Format_ARGB32)
    icon.fill(Qt.GlobalColor.transparent)
    p = QPainter(icon)
    p.drawImage((64 - big.width()) // 2, (64 - big.height()) // 2, big)
    p.end()
    icon.save(str(out / "icon.png"))
    icon.save(str(out / "icon.ico"))

    write_preview(out / "preview.png", result)
    marker = {"made_by": "tools/make_pet_from_picture.py", "picture": str(picture), "options": options,
              "note": "Running the tool again replaces this art without a backup."}
    (out / MARKER).write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")


def write_preview(path: Path, result: Result) -> None:
    """A contact sheet: one row per animation, frames scaled up, on a dark
    and a light strip so you can judge the outline on both."""
    fw, fh = result.frame_w, result.frame_h
    k = max(3, 160 // fh)
    label_w, gap = 110, 6
    cols = max(len(fs) for fs, _ in result.anims.values())
    rows = list(result.anims.items())
    W = label_w + cols * (fw * k + gap) + gap
    H = len(rows) * (fh * k + gap) + gap
    sheet = QImage(W, H, QImage.Format.Format_ARGB32)
    sheet.fill(QColor(38, 40, 50))
    p = QPainter(sheet)
    p.setFont(QFont("Segoe UI", 10))
    for r, (name, (frames, _)) in enumerate(rows):
        y = gap + r * (fh * k + gap)
        p.setPen(QColor(220, 222, 230))
        p.drawText(QRect(8, y, label_w - 12, fh * k), Qt.AlignmentFlag.AlignVCenter, name)
        for i, f in enumerate(frames):
            x = label_w + i * (fw * k + gap)
            p.fillRect(x, y, fw * k, fh * k // 2, QColor(58, 62, 76))   # dark wallpaper
            p.fillRect(x, y + fh * k // 2, fw * k, fh * k - fh * k // 2, QColor(214, 216, 222))  # light
            img = f.to_qimage().scaled(fw * k, fh * k, Qt.AspectRatioMode.IgnoreAspectRatio,
                                       Qt.TransformationMode.FastTransformation)
            p.drawImage(x, y, img)
    p.end()
    sheet.save(str(path))


# --------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("picture", type=Path, help="the picture of your character")
    ap.add_argument("--height", type=int, default=32,
                    help="art height in pixels, outline included (default 32: Small/Medium/Large = x2/x3/x4). "
                         "48 keeps more detail but Small and Medium then look the same size.")
    ap.add_argument("--faces", choices=("front", "left", "right"), default="front",
                    help="which way the character faces in the picture (default front)")
    ap.add_argument("--colors", type=int, default=12, help="how many colours to keep (0 = all; default 12)")
    ap.add_argument("--tolerance", type=int, default=40,
                    help="how different from the background colour a pixel must be to stay (default 40)")
    ap.add_argument("--keep-background", action="store_true", help="don't remove the background")
    ap.add_argument("--no-outline", action="store_true", help="don't add a dark 1 px outline")
    ap.add_argument("--no-eyes", action="store_true", help="don't look for eyes (no blinking)")
    ap.add_argument("--neck", type=float, default=None,
                    help="where the head ends, as a fraction of the height from the top (e.g. 0.55); "
                         "found automatically by default")
    ap.add_argument("--out", type=Path, default=ROOT / "my_assets",
                    help="where to write the art (default: my_assets, which the pet loads first)")
    args = ap.parse_args(argv)

    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])  # noqa: F841 (image plugins, fonts)
    img = QImage(str(args.picture))
    if img.isNull():
        print(f"Could not read {args.picture}. Use a PNG, JPG, WebP, BMP, GIF or TIFF file.", file=sys.stderr)
        return 2
    height = max(12, min(128, args.height))
    options = {"height": height, "faces": args.faces, "colors": args.colors, "tolerance": args.tolerance,
               "keep_background": args.keep_background, "outline": not args.no_outline,
               "eyes": not args.no_eyes, "neck": args.neck}
    try:
        result = make_pet(img, height=height, faces=args.faces, colors=args.colors, tolerance=args.tolerance,
                          keep_background=args.keep_background, outline=not args.no_outline,
                          eyes=not args.no_eyes, neck=args.neck)
    except ValueError as exc:
        print(f"Couldn't make a pet from that picture: {exc}", file=sys.stderr)
        return 1

    out = args.out.resolve()
    try:
        backup = prepare_out(out)
    except OSError as exc:
        print(f"Couldn't make room in {out} ({exc}). Is a file in it open somewhere?", file=sys.stderr)
        return 1
    write_art(out, result, args.picture.resolve(), options)

    for note in result.notes:
        print("  " + note)
    print(f"  frames: {result.frame_w}x{result.frame_h} px, {len(result.anims)} animations")
    if backup:
        print(f"  your previous art is in {backup}")
    print(f"Done. Preview: {out / 'preview.png'}")
    print("Restart the pet to see it (right-click > Quit, then run.bat).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
