"""Sprite loading and crisp pixel-art rendering.

Supported layouts inside an assets folder (mix freely, per animation):

  * Sprite sheet:     idle.png  (+ optional idle.json with frame size/count/fps)
  * Numbered frames:  idle/idle_0.png, idle/idle_1.png ...   (or idle/0.png ...)
                      or idle_0.png, idle_1.png ... directly in assets/
                      (+ optional idle/idle.json or idle.json for fps etc.)
  * Manifest:         assets/animations.json can set "defaults" and override
                      any animation (it wins over the per-animation json).

Nothing in here raises on bad input. A broken PNG or JSON costs only that
animation, which then falls back to a sensible substitute (ultimately idle),
and if even idle is unusable a tiny built-in knight is drawn in code.
"""
from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap, QRegion, QTransform

log = logging.getLogger(__name__)

REQUIRED = ("idle", "blink", "look_left", "look_right", "sit", "sleep",
            "walk", "react", "drag", "fall", "land")
OPTIONAL = ("special", "walk_left")

# What to use when an animation is missing. "~name" means "name, mirrored".
FALLBACKS: dict[str, list[str]] = {
    "blink": ["idle"],
    "look_left": ["~look_right", "idle"],
    "look_right": ["~look_left", "idle"],
    "sit": ["idle"],
    "sleep": ["sit", "idle"],
    "walk": ["idle"],
    "walk_left": ["~walk", "idle"],
    "react": ["idle"],
    "special": ["react", "idle"],
    "drag": ["fall", "idle"],
    "fall": ["drag", "idle"],
    "land": ["idle"],
}
LOOPING = {"idle", "walk", "walk_left", "drag", "fall", "sleep", "sit"}
DEFAULT_FPS = 6.0
ALPHA_THRESHOLD = 128  # pixels at least this opaque are "the knight" (clickable)


@dataclass
class Animation:
    name: str
    frames: list[QImage]
    frame_ms: list[int]
    loop: bool = False
    loop_from: int = 0  # after the first pass, loop from this frame (intro + loop)
    source: str = "built-in"

    @property
    def duration_ms(self) -> int:
        return sum(self.frame_ms)


# --------------------------------------------------------------------------
# Small, defensive helpers
# --------------------------------------------------------------------------
def _num(value, default: float, lo: float, hi: float) -> float:
    try:
        v = float(value)
        if math.isnan(v):
            raise ValueError
        return min(max(v, lo), hi)
    except (TypeError, ValueError):
        return default


def _read_json(path: Path) -> dict:
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
            log.warning("sprites: %s is not a JSON object; ignoring it", path)
    except Exception as exc:  # noqa: BLE001
        log.warning("sprites: could not read %s (%s); ignoring it", path, exc)
    return {}


def _load_image(path: Path) -> QImage | None:
    img = QImage(str(path))  # never raises: returns a null image on failure
    if img.isNull():
        log.warning("sprites: could not decode %s; skipping it", path)
        return None
    return img.convertToFormat(QImage.Format.Format_ARGB32)


def _mirrored(img: QImage) -> QImage:
    return img.transformed(QTransform().scale(-1, 1), Qt.TransformationMode.FastTransformation)


def opaque_runs(img: QImage) -> list[tuple[int, int, int]]:
    """(x, y, width) for every horizontal run of opaque pixels."""
    img = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    data = bytes(img.constBits())[: bpl * h]
    runs = []
    for y in range(h):
        row = y * bpl
        x = 0
        while x < w:
            if data[row + x * 4 + 3] >= ALPHA_THRESHOLD:  # ARGB32 is BGRA in memory
                start = x
                while x < w and data[row + x * 4 + 3] >= ALPHA_THRESHOLD:
                    x += 1
                runs.append((start, y, x - start))
            else:
                x += 1
    return runs


def opaque_bounds(img: QImage) -> QRect:
    runs = opaque_runs(img)
    if not runs:
        return QRect(0, 0, img.width(), img.height())
    x0 = min(r[0] for r in runs)
    x1 = max(r[0] + r[2] for r in runs)
    y0 = min(r[1] for r in runs)
    y1 = max(r[1] for r in runs) + 1
    return QRect(x0, y0, x1 - x0, y1 - y0)


def emergency_idle() -> Animation:
    """A last-resort knight drawn in code, so the app still runs with no art."""
    frames = []
    for bob in (0, 1):
        img = QImage(32, 40, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(62, 78, 112))
        p.drawRect(10, 27, 12, 12)                    # body
        p.setBrush(QColor(138, 148, 166))
        p.drawEllipse(9, 12 + bob, 14, 14)            # round head
        p.setBrush(QColor(36, 40, 54))
        p.drawRect(11, 18 + bob, 10, 3)               # visor
        p.setBrush(QColor(255, 230, 160))
        p.drawRect(12, 18 + bob, 2, 2)                # two eyes
        p.drawRect(18, 18 + bob, 2, 2)
        p.end()
        frames.append(img)
    return Animation("idle", frames, [1400, 1400], loop=True, source="built-in emergency sprite")


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------
class SpriteLibrary:
    def __init__(self, asset_dirs: list[Path]):
        self.dirs = [Path(d) for d in asset_dirs if Path(d).is_dir()]
        self._manifest = {d: _read_json(d / "animations.json") for d in self.dirs}
        self._anims: dict[str, Animation] = {}
        self.fallbacks: dict[str, str] = {}  # name -> what it fell back to
        self._load_everything()
        self._char_box = opaque_bounds(self.get("idle").frames[0])

    # -- public -----------------------------------------------------------
    def get(self, name: str) -> Animation:
        """Always returns something playable."""
        return self._anims.get(name) or self._anims["idle"]

    def has(self, name: str) -> bool:
        return name in self._anims

    def names(self) -> list[str]:
        return list(self._anims)

    def character_box(self) -> QRect:
        """Opaque bounds of idle frame 0, in source pixels (sizes the knight)."""
        return QRect(self._char_box)

    def canvas_size(self) -> tuple[int, int]:
        """Largest frame across all animations (frames are bottom-centred)."""
        w = max(f.width() for a in self._anims.values() for f in a.frames)
        h = max(f.height() for a in self._anims.values() for f in a.frames)
        return w, h

    def icon_image(self, size: int = 64) -> QImage:
        """idle frame 0, cropped and scaled up by a whole factor (stays crisp)."""
        src = self.get("idle").frames[0].copy(self._char_box)
        k = size // max(src.width(), src.height())
        if k >= 1:
            big = src.scaled(src.width() * k, src.height() * k,
                             Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        else:  # smaller than the art itself (16px tray icon): shrink to fit
            big = src.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        out = QImage(size, size, QImage.Format.Format_ARGB32)
        out.fill(Qt.GlobalColor.transparent)
        p = QPainter(out)
        p.drawImage((size - big.width()) // 2, (size - big.height()) // 2, big)
        p.end()
        return out

    def sound_file(self, name: str) -> Path | None:
        for d in self.dirs:
            p = d / "sounds" / f"{name}.wav"
            if p.is_file():
                return p
        return None

    # -- loading ----------------------------------------------------------
    def _load_everything(self) -> None:
        names = list(REQUIRED) + list(OPTIONAL)
        for d in self.dirs:
            extra = self._manifest[d].get("animations", {})
            if isinstance(extra, dict):
                names += [n for n in extra if isinstance(n, str) and n not in names]

        loaded: dict[str, Animation] = {}
        for name in names:
            for d in self.dirs:
                try:
                    anim = self._load_one(d, name)
                except Exception as exc:  # noqa: BLE001 - belt and braces
                    log.warning("sprites: failed to load %r from %s (%s)", name, d, exc)
                    anim = None
                if anim:
                    loaded[name] = anim
                    break

        if "idle" not in loaded:
            log.warning("sprites: no usable 'idle' animation found; using the built-in sprite")
            loaded["idle"] = emergency_idle()

        for name in names:
            if name in loaded:
                continue
            for alt in FALLBACKS.get(name, ["idle"]):
                base = alt.lstrip("~")
                if base not in loaded:
                    continue
                src = loaded[base]
                frames = [_mirrored(f) for f in src.frames] if alt.startswith("~") else src.frames
                loop = name in LOOPING
                loaded[name] = Animation(name, frames, list(src.frame_ms), loop,
                                         src.loop_from if loop else 0, f"fallback: {alt}")
                self.fallbacks[name] = alt
                if name in REQUIRED:
                    log.info("sprites: %r is missing; using %s instead", name, alt)
                break
        self._anims = loaded

    def _load_one(self, d: Path, name: str) -> Animation | None:
        manifest = self._manifest[d]
        layers: list = [manifest.get("defaults")]  # lowest priority first
        for side in (d / f"{name}.json", d / name / f"{name}.json", d / name / "meta.json"):
            if side.is_file():
                layers.append(_read_json(side))
                break
        entries = manifest.get("animations")
        layers.append(entries.get(name) if isinstance(entries, dict) else None)
        meta: dict = {}
        for layer in layers:
            if not isinstance(layer, dict):
                continue
            if "fps" in layer and "frame_ms" not in layer:
                meta.pop("frame_ms", None)  # a later "fps" beats an earlier "frame_ms"
            meta.update(layer)

        frames: list[QImage] = []
        source = ""
        sheet = meta.get("sheet")
        sheet_path = d / sheet if isinstance(sheet, str) else d / f"{name}.png"
        if sheet_path.is_file():
            frames = self._slice_sheet(sheet_path, meta)
            source = sheet_path.name
        if not frames:
            folder = meta.get("folder")
            frames, source = self._numbered(d, name, folder if isinstance(folder, str) else None)
        if not frames:
            return None

        n = len(frames)
        fps = _num(meta.get("fps"), DEFAULT_FPS, 0.1, 60.0)
        raw_ms = meta.get("frame_ms")
        if isinstance(raw_ms, (int, float)):
            durations = [raw_ms] * n
        elif isinstance(raw_ms, list) and raw_ms:
            durations = (raw_ms + [raw_ms[-1]] * n)[:n]
        else:
            durations = [1000.0 / fps] * n
        durations = [int(_num(v, 1000.0 / fps, 16, 60000)) for v in durations]

        loop = meta.get("loop", name in LOOPING)
        loop = loop if isinstance(loop, bool) else name in LOOPING
        loop_from = int(_num(meta.get("loop_from", 0), 0, 0, n - 1))
        return Animation(name, frames, durations, loop, loop_from, f"{d.name}/{source}")

    def _slice_sheet(self, path: Path, meta: dict) -> list[QImage]:
        img = _load_image(path)
        if img is None:
            return []
        count = int(_num(meta.get("frames"), 0, 0, 10000))
        fh = int(_num(meta.get("frame_height"), img.height(), 1, img.height()))
        default_w = img.width() // count if count else fh  # square frames unless told otherwise
        fw = int(_num(meta.get("frame_width"), default_w, 1, img.width()))
        cols, rows = img.width() // fw, img.height() // fh
        available = cols * rows
        if available == 0:
            log.warning("sprites: %s is smaller than one %dx%d frame", path, fw, fh)
            return []
        if count > available:
            log.warning("sprites: %s has room for %d frames, not %d", path.name, available, count)
        count = min(count or available, available)
        return [img.copy(QRect((i % cols) * fw, (i // cols) * fh, fw, fh)) for i in range(count)]

    def _numbered(self, d: Path, name: str, folder: str | None) -> tuple[list[QImage], str]:
        """Frames named <name>_0.png, <name>1.png, 0.png ... sorted by number."""
        pattern = re.compile(r"^(?P<prefix>.*?)(?P<num>\d+)\.png$", re.IGNORECASE)
        candidates: list[tuple[Path, bool]] = []  # (folder, prefix may be empty)
        if folder:
            candidates.append((d / folder, True))
        candidates += [(d / name, True), (d, False)]
        for where, allow_bare in candidates:
            if not where.is_dir():
                continue
            found = []
            for p in where.iterdir():
                m = pattern.match(p.name)
                if not m:
                    continue
                prefix = m.group("prefix").rstrip("_- ").lower()
                if prefix == name.lower() or (allow_bare and prefix == ""):
                    found.append((int(m.group("num")), p))
            frames = [img for _, p in sorted(found) if (img := _load_image(p)) is not None]
            if frames:
                return frames, f"{where.name}/{name}_N.png"
        return [], ""


# --------------------------------------------------------------------------
# Rendering: integer device-pixel scaling + click masks, cached per frame
# --------------------------------------------------------------------------
@dataclass
class RenderedFrame:
    pixmap: QPixmap
    offset: QPointF  # where to draw it, logical window coordinates
    mask: QRegion    # its opaque pixels, logical window coordinates


@dataclass
class FrameRenderer:
    """Scales frames by a whole number of *device* pixels per art pixel.

    At 150% Windows scaling a "3x" logical scale would be 4.5 device pixels
    per art pixel (uneven, blurry columns). Choosing k device pixels and
    giving the pixmap the screen's devicePixelRatio keeps every art pixel an
    identical k x k block on any monitor.
    """
    lib: SpriteLibrary
    k: int
    dpr: float
    _cache: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        cw, ch = self.lib.canvas_size()
        self.device_w, self.device_h = cw * self.k, ch * self.k
        self.logical_w = math.ceil(self.device_w / self.dpr - 1e-6)
        self.logical_h = math.ceil(self.device_h / self.dpr - 1e-6)
        box = self.lib.character_box()
        fh = self.lib.get("idle").frames[0].height()
        # top of the character (idle frame 0) in logical window coordinates
        self.char_top = (self.device_h - (fh - box.top()) * self.k) / self.dpr

    @property
    def art_px(self) -> float:
        """Size of one art pixel in logical pixels."""
        return self.k / self.dpr

    def frame(self, anim: Animation, index: int) -> RenderedFrame:
        key = (id(anim), index)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        src = anim.frames[index]
        k, dpr = self.k, self.dpr
        # FastTransformation = nearest neighbour. Never smooth pixel art.
        big = src.scaled(src.width() * k, src.height() * k,
                         Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        pm = QPixmap.fromImage(big)
        pm.setDevicePixelRatio(dpr)
        xd = (self.device_w - big.width()) // 2   # bottom-centre in the canvas
        yd = self.device_h - big.height()
        mask = QRegion()
        for x, y, w in opaque_runs(src):
            # device rect of this run -> logical, rounded *outwards* so the
            # mask always covers every painted device pixel at any DPI.
            x0, y0 = xd + x * k, yd + y * k
            x1, y1 = x0 + w * k, y0 + k
            lx0, ly0 = math.floor(x0 / dpr), math.floor(y0 / dpr)
            lx1, ly1 = math.ceil(x1 / dpr - 1e-6), math.ceil(y1 / dpr - 1e-6)
            mask = mask.united(QRect(lx0, ly0, lx1 - lx0, ly1 - ly0))
        rf = RenderedFrame(pm, QPointF(xd / dpr, yd / dpr), mask)
        self._cache[key] = rf
        return rf
