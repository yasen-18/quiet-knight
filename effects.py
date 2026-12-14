"""Speech bubbles and small floating particles (z's, hearts, sparkles, ?/!).

They live in their own window, separate from the knight, for one reason:
this window is created with Qt.WindowTransparentForInput, which on Windows
sets WS_EX_TRANSPARENT | WS_EX_LAYERED. Such a window is invisible to the
mouse, so a bubble floating over your editor never eats a click. The knight's
own window can't do that, because it has to stay clickable.

The window hides itself whenever there's nothing to draw, so it costs nothing
most of the time.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QWidget

# Tiny pixel glyphs, drawn with the same pixel size as the knight's art.
GLYPHS = {
    "z": ["####", "..#.", ".#..", "####"],
    "Z": ["#####", "...#.", "..#..", ".#...", "#####"],
    "heart": [".#.#.", "#####", "#####", ".###.", "..#.."],
    "spark": ["..#..", "..#..", "##.##", "..#..", "..#.."],
    "?": [".##.", "#..#", "...#", "..#.", "....", "..#."],
    "!": ["##", "##", "##", "##", "..", "##"],
}
COLORS = {
    "z": QColor(205, 216, 240),
    "Z": QColor(205, 216, 240),
    "heart": QColor(214, 122, 132),
    "spark": QColor(242, 222, 150),
    "?": QColor(232, 234, 242),
    "!": QColor(232, 234, 242),
}
SHADOW = QColor(27, 30, 41)
BUBBLE_FILL = QColor(244, 239, 228)
BUBBLE_EDGE = QColor(43, 47, 61)
BUBBLE_TEXT = QColor(52, 56, 70)


@dataclass
class Particle:
    glyph: str
    x: float          # local logical coordinates
    y: float
    vx: float         # art pixels per second
    vy: float
    life: float
    age: float = 0.0
    wobble: float = 0.0
    fade_in: float = 0.25

    @property
    def alpha(self) -> float:
        a = min(1.0, self.age / self.fade_in) if self.fade_in > 0 else 1.0
        tail = min(1.0, self.life * 0.4)
        left = self.life - self.age
        if left < tail:
            a *= max(0.0, left / tail)
        return a


@dataclass
class Bubble:
    text: str
    life: float
    age: float = 0.0

    @property
    def alpha(self) -> float:
        a = min(1.0, self.age / 0.35)
        left = self.life - self.age
        if left < 0.7:
            a *= max(0.0, left / 0.7)
        return a


class Effects(QWidget):
    W, H = 280, 170

    def __init__(self, always_on_top: bool = True, rng: random.Random | None = None):
        super().__init__(None)
        self.rng = rng or random.Random()
        self.setWindowTitle("Quiet Knight effects")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.set_on_top(always_on_top)
        self.setFixedSize(self.W, self.H)
        self.particles: list[Particle] = []
        self.bubble: Bubble | None = None
        self.k, self.dpr = 3, 1.0
        self.anchor = QPointF(self.W / 2, self.H)  # top-centre of the knight's head
        self.font_ = QFont("Segoe UI", 9)

    # -- setup --------------------------------------------------------------
    def set_on_top(self, on: bool) -> None:
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                 | Qt.WindowType.NoDropShadowWindowHint
                 | Qt.WindowType.WindowTransparentForInput   # click-through, always
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        if on:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        visible = self.isVisible()
        self.setWindowFlags(flags)
        if visible:
            self.show()

    def set_pixel_size(self, k: int, dpr: float) -> None:
        self.k, self.dpr = k, dpr

    @property
    def px(self) -> float:
        return self.k / self.dpr

    def follow(self, head_top: QPoint, bounds: QRect) -> None:
        """Keep the window centred over the knight's head, inside `bounds`."""
        x = head_top.x() - self.W // 2
        x = max(bounds.left(), min(x, bounds.right() + 1 - self.W))
        y = head_top.y() - self.H + 2
        self.anchor = QPointF(head_top.x() - x, head_top.y() - y)
        if self.pos() != QPoint(x, y):
            self.move(x, y)

    # -- content ------------------------------------------------------------
    @property
    def active(self) -> bool:
        return bool(self.particles) or self.bubble is not None

    def has_bubble(self) -> bool:
        return self.bubble is not None

    def say(self, text: str) -> None:
        life = min(7.0, max(3.5, 2.5 + 0.06 * len(text)))
        self.bubble = Bubble(text, life)
        self._wake()

    def clear(self) -> None:
        self.particles.clear()
        self.bubble = None
        self.hide()

    def emit_effect(self, kind: str, count: int = 1) -> None:
        ax, ay = self.anchor.x(), self.anchor.y()
        px, r = self.px, self.rng
        for i in range(count):
            if kind == "z":
                glyph = "Z" if r.random() < 0.35 else "z"
                self.particles.append(Particle(glyph, ax + 4 * px, ay + 3 * px, 2.0, -5.0, 2.8,
                                               wobble=r.uniform(0, 6.28)))
            elif kind == "heart":
                self.particles.append(Particle("heart", ax + r.uniform(-5, 5) * px - 2.5 * px,
                                               ay - (1 + i * 3) * px, r.uniform(-1.5, 1.5), -7.0,
                                               1.5, fade_in=0.1))
            elif kind == "spark":
                self.particles.append(Particle("spark", ax + r.uniform(-11, 9) * px,
                                               ay + r.uniform(-4, 8) * px, 0.0, -2.0,
                                               r.uniform(0.7, 1.1), fade_in=0.15))
            elif kind in ("?", "!"):
                self.particles.append(Particle(kind, ax + 5 * px, ay - 2 * px, 0.0, -1.0, 1.7,
                                               fade_in=0.1))
        self._wake()

    def _wake(self) -> None:
        if not self.isVisible():
            self.show()
            self.raise_()
        self.update()

    # -- animation ----------------------------------------------------------
    def tick(self, dt: float) -> bool:
        """Advance everything by dt seconds. Returns True while active."""
        if not self.active:
            return False
        px = self.px
        for p in self.particles:
            p.age += dt
            p.x += p.vx * px * dt
            p.y += p.vy * px * dt
            if p.wobble:
                p.x += math.sin(p.age * 2.4 + p.wobble) * px * 0.6 * dt
        self.particles = [p for p in self.particles if p.age < p.life]
        if self.bubble:
            self.bubble.age += dt
            if self.bubble.age >= self.bubble.life:
                self.bubble = None
        if self.active:
            self.update()
        else:
            self.hide()
        return self.active

    # -- painting -----------------------------------------------------------
    def _snap(self, v: float) -> float:
        """Snap a logical coordinate to the device-pixel grid (stays crisp)."""
        return round(v * self.dpr) / self.dpr

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        for part in self.particles:
            self._draw_glyph(p, part)
        if self.bubble:
            self._draw_bubble(p, self.bubble)
        p.end()

    def _draw_glyph(self, p: QPainter, part: Particle) -> None:
        rows = GLYPHS[part.glyph]
        px = self.px
        a = part.alpha
        x0, y0 = self._snap(part.x), self._snap(part.y)
        shadow = QColor(SHADOW)
        shadow.setAlphaF(0.55 * a)
        color = QColor(COLORS[part.glyph])
        color.setAlphaF(a)
        for dx, dy, col in ((px, px, shadow), (0, 0, color)):  # soft drop shadow
            for gy, row in enumerate(rows):
                for gx, ch in enumerate(row):
                    if ch == "#":
                        p.fillRect(QRectF(x0 + gx * px + dx, y0 + gy * px + dy, px, px), col)

    def _draw_bubble(self, p: QPainter, b: Bubble) -> None:
        a = b.alpha
        if a <= 0:
            return
        fm = QFontMetrics(self.font_)
        text_rect = fm.boundingRect(QRect(0, 0, 190, 400),
                                    int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), b.text)
        e = max(1.0, round(self.px * 0.67 * self.dpr) / self.dpr)  # border thickness
        pad_x, pad_y = 9, 5
        bw = text_rect.width() + 2 * pad_x
        bh = text_rect.height() + 2 * pad_y
        tail = 3 * e
        bx = self.anchor.x() - bw / 2
        bx = max(2.0, min(bx, self.W - bw - 2))
        by = self.anchor.y() - bh - tail - 4 * e
        bx, by = self._snap(bx), self._snap(by)

        edge = QColor(BUBBLE_EDGE)
        edge.setAlphaF(0.85 * a)
        fill = QColor(BUBBLE_FILL)
        fill.setAlphaF(0.94 * a)
        # Pixel-style box: notched corners instead of anti-aliased rounding.
        p.fillRect(QRectF(bx + e, by, bw - 2 * e, bh), edge)
        p.fillRect(QRectF(bx, by + e, bw, bh - 2 * e), edge)
        p.fillRect(QRectF(bx + 2 * e, by + e, bw - 4 * e, bh - 2 * e), fill)
        p.fillRect(QRectF(bx + e, by + 2 * e, bw - 2 * e, bh - 4 * e), fill)
        # stepped tail pointing at the knight
        tx = self._snap(min(max(self.anchor.x() - e, bx + 3 * e), bx + bw - 5 * e))
        ty = by + bh
        p.fillRect(QRectF(tx - e, ty - e, 3 * e, e), fill)
        p.fillRect(QRectF(tx - 2 * e, ty - e, e, 2 * e), edge)
        p.fillRect(QRectF(tx + 2 * e, ty - e, e, e), edge)
        p.fillRect(QRectF(tx - e, ty, 2 * e, e), fill)
        p.fillRect(QRectF(tx + e, ty, e, e), edge)
        p.fillRect(QRectF(tx - e, ty + e, e, e), fill)
        p.fillRect(QRectF(tx - 2 * e, ty + e, e, 2 * e), edge)
        p.fillRect(QRectF(tx, ty + e, e, e), edge)
        p.fillRect(QRectF(tx - e, ty + 2 * e, e, e), edge)

        text = QColor(BUBBLE_TEXT)
        text.setAlphaF(a)
        p.setPen(text)
        p.setFont(self.font_)
        p.drawText(QRectF(bx, by, bw, bh),
                   int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap), b.text)
