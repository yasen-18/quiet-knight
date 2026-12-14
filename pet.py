"""The knight: its window, rendering, input handling and behaviour.

Behaviour is a small state machine. Each state may have an `_enter_<state>`
method and has a `_tick_<state>` method; `_set_state()` switches between them
(and logs it). Choices are weighted-random with cooldowns, so the knight
never settles into a robotic loop.

Windows notes (the non-obvious bits) are next to the code that needs them:
see `_window_flags()`, `__init__` (translucency) and `_apply_frame()` (the
click-through mask).
"""
from __future__ import annotations

import ctypes
import json
import logging
import math
import os
import random
import sys
import time
from enum import Enum

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

import settings as settings_mod
from effects import Effects
from sprites import FrameRenderer, SpriteLibrary

try:
    import winsound
except ImportError:  # not on Windows
    winsound = None

log = logging.getLogger(__name__)

DRAG_THRESHOLD = 4     # px the mouse must travel before a press becomes a drag
GRAVITY = 900.0        # art pixels / s^2
MAX_FALL = 800.0       # art pixels / s
WALK_SPEED = 9.0       # art pixels / s


class S(str, Enum):
    IDLE = "idle"
    BLINK = "blink"
    LOOK = "look"
    SIT = "sit"
    STAND = "stand"       # getting up (sit animation, played backwards)
    SLEEP = "sleep"
    WALK = "walk"
    REACT = "react"
    SPECIAL = "special"
    DRAG = "drag"
    FALL = "fall"
    LAND = "land"


# --------------------------------------------------------------------------
# Windows helper: how long since the user last touched keyboard or mouse.
# GetLastInputInfo is a plain per-session query: no hooks, no admin rights.
# --------------------------------------------------------------------------
class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]


def system_idle_seconds() -> float:
    if sys.platform != "win32":
        return 0.0
    try:
        info = _LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        now = ctypes.windll.kernel32.GetTickCount()
        return ((now - info.dwTime) & 0xFFFFFFFF) / 1000.0  # tick count wraps at 49 days
    except Exception:  # noqa: BLE001
        return 0.0


# --------------------------------------------------------------------------
class AnimPlayer:
    """Plays one Animation: frame timing, looping (with an intro), reverse."""
    REVERSE_MAX_MS = 250  # getting up should be quick, whatever the sit timing

    def __init__(self) -> None:
        self.anim = None
        self.order: list[int] = []
        self.pos = 0
        self.elapsed = 0.0
        self.done = False
        self.reverse = False

    def play(self, anim, reverse: bool = False, restart: bool = True) -> bool:
        if not restart and anim is self.anim and reverse == self.reverse:
            return False
        n = len(anim.frames)
        self.anim, self.reverse = anim, reverse
        self.pos, self.elapsed, self.done = 0, 0.0, False
        if reverse:  # back out of the intro only (for "sit" that's: stand up)
            start = min(anim.loop_from, n - 1) if anim.loop_from > 0 else n - 1
            self.order = list(range(start, -1, -1))
        else:
            self.order = list(range(n))
        return True

    @property
    def index(self) -> int:
        return self.order[self.pos]

    def _duration(self) -> float:
        ms = self.anim.frame_ms[self.index]
        return min(ms, self.REVERSE_MAX_MS) if self.reverse else ms

    def advance(self, ms: float) -> bool:
        """Returns True if the visible frame changed."""
        if self.anim is None or self.done:
            return False
        self.elapsed += ms
        changed = False
        while self.elapsed >= self._duration():
            self.elapsed -= self._duration()
            if self.pos + 1 < len(self.order):
                self.pos += 1
                changed = True
            elif self.anim.loop and not self.reverse:
                new = min(self.anim.loop_from, len(self.order) - 1)
                changed = changed or new != self.pos
                self.pos = new
            else:
                self.done = True
                self.elapsed = 0.0
                break
        return changed


# --------------------------------------------------------------------------
class Pet(QWidget):
    statusChanged = Signal(str)

    def __init__(self, settings: settings_mod.Settings, lib: SpriteLibrary, *,
                 fast: bool = False, clock=None, rng: random.Random | None = None,
                 cursor=None, idle_seconds=None, lines_loader=None):
        super().__init__(None)
        self.settings = settings
        self.lib = lib
        self.fast = fast
        self._scale = 0.08 if fast else 1.0        # --fast: long timers x0.08
        self._now = clock or time.monotonic         # injectable for tests
        self.rng = rng or random.Random()
        self._cursor = cursor or QCursor.pos
        self._idle_seconds = idle_seconds or system_idle_seconds
        self._load_lines = lines_loader or settings_mod.load_lines

        self.setWindowTitle("Quiet Knight")
        self.setWindowFlags(self._window_flags())
        # WA_TranslucentBackground makes Qt create a *layered* window
        # (WS_EX_LAYERED) and hand Windows our ARGB pixels each frame, so the
        # desktop shows through everywhere the sprite is transparent.
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        # Appearing (or re-appearing) never activates us / steals focus.
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)  # hover + petting without a button held

        self.effects = Effects(settings.always_on_top, self.rng)
        self.player = AnimPlayer()
        self.renderer: FrameRenderer | None = None
        self.art_px = 3.0
        self._current = None
        self._mask = None
        self._frame_dirty = True
        self._menu = None
        self._hooked_handle = None
        self._screens_hooked = False

        now = self._now()
        self.state = S.IDLE
        self.state_since = now
        self.sd: dict = {}  # per-state data, reset on every state change
        self.last_interaction = now
        self._sleep_threshold = 0.0
        self._reroll_sleepiness()
        # sitting and walking shouldn't happen in the first minute
        self._last_action = {"sit": now, "walk": now, "look": now - 5}
        self._focus_end: float | None = None
        self._next_poll = now
        self._next_bubble = now + self._bubble_delay()
        self._line_bags: dict[str, list[str]] = {}
        self._last_tick = now

        self._press: QPoint | None = None
        self._grab = QPointF()
        self._dragging = False
        self._pet_dir = 0
        self._pet_last_x: int | None = None
        self._pet_flips: list[float] = []
        self._last_petted = -1e9

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.CoarseTimer)
        self._timer.timeout.connect(self._tick)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        # wait a moment before treating a click as single: it may become a double
        self._click_timer.setInterval(min(QApplication.doubleClickInterval(), 320))
        self._click_timer.timeout.connect(self.on_click)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(800)
        self._save_timer.timeout.connect(self._save_now)

        self.foot = QPointF(0, 0)
        self._rebuild(initial=True)
        self.foot = self._initial_foot()
        self.home_x = self.foot.x()
        self._ensure_on_screen()
        self._play("idle")

    # ======================================================================
    # Window setup
    # ======================================================================
    def _window_flags(self) -> Qt.WindowType:
        # Frameless + Tool: no title bar, and Tool windows (WS_EX_TOOLWINDOW)
        #   get no taskbar button and stay out of Alt+Tab.
        # WindowDoesNotAcceptFocus -> WS_EX_NOACTIVATE: clicking or dragging
        #   the knight never steals keyboard focus from the app you're in.
        # WindowStaysOnTopHint -> WS_EX_TOPMOST (SetWindowPos HWND_TOPMOST):
        #   stays above normal windows; still below full-screen games etc.
        flags = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
                 | Qt.WindowType.NoDropShadowWindowHint
                 | Qt.WindowType.WindowDoesNotAcceptFocus)
        if self.settings.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        return flags

    def start(self) -> None:
        self._set_state(S.IDLE, "hello")
        # Set the first frame *and its click mask* before the window exists:
        # Qt applies a stored mask when it creates the native window, so there
        # is never a moment where the whole rectangle swallows clicks.
        self._apply_frame()
        self.show()
        self._hook_screens()
        self._rebuild()  # now with the real screen's devicePixelRatio
        self._ensure_on_screen()
        self._last_tick = self._now()
        self._timer.start(self._interval())
        log.info("started: foot=(%.0f, %.0f) size=%dx%d art_px=%.2f",
                 self.foot.x(), self.foot.y(), self.width(), self.height(), self.art_px)

    def _hook_screens(self) -> None:
        handle = self.windowHandle()
        if handle is not None and handle is not self._hooked_handle:
            handle.screenChanged.connect(lambda _s: QTimer.singleShot(0, self._rebuild))
            self._hooked_handle = handle
        if not self._screens_hooked:
            app = QGuiApplication.instance()
            app.screenAdded.connect(self._on_screen_added)
            app.screenRemoved.connect(self._screens_changed)
            app.primaryScreenChanged.connect(self._screens_changed)
            for s in app.screens():
                self._watch_screen(s)
            self._screens_hooked = True

    def _watch_screen(self, s) -> None:
        s.availableGeometryChanged.connect(self._screens_changed)  # taskbar moved/resized
        s.geometryChanged.connect(self._screens_changed)           # resolution changed

    def _on_screen_added(self, s) -> None:
        self._watch_screen(s)
        self._screens_changed()

    def _screens_changed(self, *_args) -> None:
        QTimer.singleShot(300, self._after_screens_changed)  # let Windows settle first

    def _after_screens_changed(self) -> None:
        self._rebuild()
        self._ensure_on_screen()
        log.info("screens changed; now at foot=(%.0f, %.0f)", self.foot.x(), self.foot.y())

    def event(self, e) -> bool:
        if e.type() == QEvent.Type.DevicePixelRatioChange:  # moved to a monitor with other scaling
            QTimer.singleShot(0, self._rebuild)
        return super().event(e)

    # ======================================================================
    # Geometry
    # ======================================================================
    def _dpr(self) -> float:
        handle = self.windowHandle()
        if handle is not None and self.isVisible():
            return handle.devicePixelRatio()
        if self.renderer is not None:
            return self._screen_for(self._center()).devicePixelRatio()
        return QGuiApplication.primaryScreen().devicePixelRatio()

    def _rebuild(self, initial: bool = False) -> None:
        """(Re)create the frame cache for the current size setting and DPI."""
        dpr = self._dpr()
        char_h = max(1, self.lib.character_box().height())
        target = self.settings.size_px.get(self.settings.size, 96)
        k = max(1, int(target * dpr / char_h + 0.5))
        if self.renderer and self.renderer.k == k and abs(self.renderer.dpr - dpr) < 1e-3:
            return
        old_w, old_h = self.width(), self.height()
        self.renderer = FrameRenderer(self.lib, k, dpr)
        self.art_px = self.renderer.art_px
        self.setFixedSize(self.renderer.logical_w, self.renderer.logical_h)
        if self._dragging and old_w and old_h:  # keep holding the same spot
            self._grab = QPointF(self._grab.x() * self.width() / old_w,
                                 self._grab.y() * self.height() / old_h)
        self.effects.set_pixel_size(k, dpr)
        self._mask = None
        self._frame_dirty = True
        log.info("render: %d device px per art pixel (dpr %.2f) -> window %dx%d",
                 k, dpr, self.width(), self.height())
        if not initial:
            self._set_foot(self.foot.x(), self.foot.y())
            self._ensure_on_screen()
            self._apply_frame()

    def _center(self) -> QPointF:
        return QPointF(self.foot.x(), self.foot.y() - self.height() / 2)

    def _screen_for(self, pt: QPointF):
        p = pt.toPoint()
        screen = QGuiApplication.screenAt(p)
        if screen is not None:
            return screen
        # In a gap between monitors (or off the desktop): nearest screen wins.
        best, best_d = None, float("inf")
        for s in QGuiApplication.screens():
            g = s.availableGeometry()
            dx = max(g.left() - p.x(), 0, p.x() - g.right())
            dy = max(g.top() - p.y(), 0, p.y() - g.bottom())
            if dx * dx + dy * dy < best_d:
                best, best_d = s, dx * dx + dy * dy
        return best or QGuiApplication.primaryScreen()

    def _ground(self, pt: QPointF):
        """(floor y, min foot x, max foot x, available rect) for the screen at pt.

        availableGeometry() excludes the taskbar (wherever it is docked), so
        "the floor" is the taskbar's top edge, or the screen bottom if the
        taskbar lives elsewhere or auto-hides.
        """
        g = self._screen_for(pt).availableGeometry()
        half = self.width() / 2
        lo, hi = g.left() + half, g.right() + 1 - half
        if lo > hi:
            lo = hi = g.center().x()
        return g.bottom() + 1, lo, hi, g

    def _initial_foot(self) -> QPointF:
        s = self.settings
        if s.foot_x is not None and s.foot_y is not None:
            probe = QPoint(int(s.foot_x), int(s.foot_y) - 8)
            if any(sc.geometry().contains(probe) for sc in QGuiApplication.screens()):
                return QPointF(s.foot_x, s.foot_y)
            log.info("saved position (%s, %s) is off-screen now; using the corner", s.foot_x, s.foot_y)
        g = QGuiApplication.primaryScreen().availableGeometry()
        return QPointF(g.right() + 1 - self.width() / 2 - 24, g.bottom() + 1)

    def _ensure_on_screen(self) -> None:
        """Clamp into the nearest screen and stand on its floor."""
        if self._dragging:
            return
        floor, lo, hi, _ = self._ground(self._center())
        x = min(max(self.foot.x(), lo), hi)
        y = min(self.foot.y(), floor) if self.state == S.FALL else floor
        self.home_x = min(max(self.home_x, lo), hi)
        if self.state == S.WALK and "target" in self.sd:
            self.sd["target"] = min(max(self.sd["target"], lo), hi)
        self._set_foot(x, y)

    def _set_foot(self, x: float, y: float) -> None:
        self.foot = QPointF(x, y)
        nx, ny = round(x - self.width() / 2), round(y - self.height())
        if nx != self.x() or ny != self.y():
            self.move(nx, ny)
        self._follow_effects()

    def _follow_effects(self) -> None:
        if self.renderer is None:
            return
        head = QPoint(round(self.foot.x()), round(self.y() + self.renderer.char_top))
        self.effects.follow(head, self._ground(self._center())[3])

    # ======================================================================
    # Rendering
    # ======================================================================
    def _play(self, name: str, reverse: bool = False, restart: bool = True) -> None:
        if self.player.play(self.lib.get(name), reverse, restart):
            self._frame_dirty = True

    def _apply_frame(self) -> None:
        self._frame_dirty = False
        if self.renderer is None or self.player.anim is None:
            return
        rf = self.renderer.frame(self.player.anim, self.player.index)
        self._current = rf
        if self._mask is None or rf.mask != self._mask:
            # Click-through: on Windows setMask() becomes SetWindowRgn(). Outside
            # the region the window does not exist for hit-testing, so clicks
            # on transparent pixels go straight to the app underneath. The
            # region comes from this frame's alpha channel (cached per frame).
            self._mask = rf.mask
            self.setMask(rf.mask)
        self.update()

    def paintEvent(self, _event) -> None:
        if self._current is None:
            return
        p = QPainter(self)
        # The pixmap already has the screen's pixel ratio and an integer scale,
        # so this is a 1:1 device-pixel copy: no smoothing can happen.
        p.drawPixmap(self._current.offset, self._current.pixmap)
        p.end()

    def app_icon(self) -> QIcon:
        icon = QIcon()
        for size in (16, 24, 32, 48, 64):
            icon.addPixmap(QPixmap.fromImage(self.lib.icon_image(size)))
        return icon

    # ======================================================================
    # Main loop
    # ======================================================================
    def _interval(self) -> int:
        """Tick rate for the current moment. 12 FPS (settings.fps) whenever
        something moves; much slower while only breathing (frames last
        0.3-1.7 s there), so an idle knight costs next to nothing."""
        if self.state == S.FALL:
            return 16                     # smooth falls; they last under a second
        fast = int(1000 / self.settings.fps)
        if self.state == S.SLEEP:
            return 125 if self.effects.active else 250   # drifting z's
        if self.state in (S.IDLE, S.SIT, S.LOOK):
            return fast if self.effects.active else 200
        return fast

    def _retime(self) -> None:
        if self._timer.isActive():
            ms = self._interval()
            if self._timer.interval() != ms:
                self._timer.setInterval(ms)

    def _tick(self) -> None:
        now = self._now()
        dt = min(max(now - self._last_tick, 0.0), 0.25)
        self._last_tick = now
        if self.player.advance(dt * 1000.0):
            self._frame_dirty = True
        if (self._focus_end is not None and now >= self._focus_end
                and self.state not in (S.DRAG, S.FALL, S.LAND)):
            self._finish_focus()
        self._poll(now)
        getattr(self, f"_tick_{self.state.value}")(now, dt)
        self.effects.tick(dt)
        if self._frame_dirty:
            self._apply_frame()
        self._retime()

    def _set_state(self, new: S, reason: str = "", **data) -> None:
        old = self.state
        self.state = new
        self.state_since = self._now()
        self.sd = dict(data)
        log.info("state %s -> %s%s", old.value, new.value, f" ({reason})" if reason else "")
        enter = getattr(self, f"_enter_{new.value}", None)
        if enter:
            enter()
        self._retime()
        if self._frame_dirty and self.isVisible():
            self._apply_frame()  # respond immediately, not on the next tick

    def _age(self, now: float) -> float:
        return now - self.state_since

    def _choose(self, now: float, options) -> str:
        """Weighted random pick. Right after an action is used its weight drops
        to zero and recovers linearly over its cooldown."""
        weighted = []
        for name, weight, cooldown in options:
            if cooldown > 0:
                since = now - self._last_action.get(name, -1e9)
                weight *= min(1.0, max(0.0, since / cooldown))
            if weight > 0:
                weighted.append((name, weight))
        if not weighted:
            return "nothing"
        r = self.rng.uniform(0, sum(w for _, w in weighted))
        for name, w in weighted:
            r -= w
            if r <= 0:
                break
        self._last_action[name] = now
        return name

    # -- timers that depend on settings ----------------------------------
    def _minutes(self, m: float) -> float:
        return m * 60.0 * self._scale

    def _reroll_sleepiness(self) -> None:
        self._sleep_threshold = self._minutes(self.settings.sleep_after_minutes) * self.rng.uniform(0.85, 1.15)

    def _bubble_delay(self) -> float:
        lo, hi = self.settings.bubble_every_minutes
        return self._minutes(self.rng.uniform(lo, hi))

    def _sleepy(self, now: float) -> bool:
        return (not self.settings.quiet_mode and not self._focus_active(now)
                and now - self.last_interaction > self._sleep_threshold)

    def _focus_active(self, now: float | None = None) -> bool:
        return self._focus_end is not None and (now if now is not None else self._now()) < self._focus_end

    # -- slow polling: user away, focus status ----------------------------
    def _poll(self, now: float) -> None:
        if now < self._next_poll:
            return
        self._next_poll = now + 2.0
        if self._focus_end is not None:
            self._emit_status()
        if not self.settings.rest_when_away or self.settings.quiet_mode or self._focus_active(now):
            return
        idle = self._idle_seconds()
        if idle >= self._minutes(self.settings.away_after_minutes):
            if self.state == S.SLEEP:
                if self.sd.get("why") not in ("away", "manual"):
                    self.sd.update(why="away", wake_at=None)  # keep napping until they're back
            elif self.state not in (S.DRAG, S.FALL, S.LAND):
                self._go_to_sleep("away")
        elif idle < 5 and self.state == S.SLEEP and self.sd.get("why") == "away":
            self.sd.update(why="welcome", wake_at=now + self.rng.uniform(1.0, 3.0))

    # ======================================================================
    # States
    # ======================================================================
    def _enter_idle(self) -> None:
        self._play("idle")
        self.sd.setdefault("next", self._now() + self.rng.uniform(1.5, 4.5))

    def _tick_idle(self, now: float, dt: float) -> None:
        if self.settings.quiet_mode:
            return  # just breathing
        if self._focus_active(now):
            return self._set_state(S.SIT, "focus", focus=True)
        if self._sleepy(now):
            return self._go_to_sleep("sleepy")
        if self._follow_cursor():
            return
        self._maybe_bubble(now)
        if abs(self.foot.x() - self.home_x) > 1.5 and self._age(now) > 2.5:
            self._start_walk(back_home=True)
            return
        if now < self.sd["next"]:
            return
        self.sd["next"] = now + self.rng.uniform(2.5, 7.0)
        choice = self._choose(now, [
            ("blink", 6.0, 2.0),
            ("look", 2.5, 10.0),
            ("sit", 1.2, 90.0),
            ("walk", 0.6, max(150.0 * self._scale, 12.0)),
            ("nothing", 3.0, 0.0),
        ])
        if choice == "blink":
            self._set_state(S.BLINK)
        elif choice == "look":
            self._set_state(S.LOOK, side=self.rng.choice(("left", "right")))
        elif choice == "sit":
            self._set_state(S.SIT, "feels like sitting")
        elif choice == "walk":
            self._start_walk()

    def _enter_blink(self) -> None:
        self._play("blink")

    def _tick_blink(self, now: float, dt: float) -> None:
        if self.player.done or self._age(now) > 2.0:
            self._set_state(S.IDLE)

    # -- looking around / at the cursor ------------------------------------
    def _cursor_side(self) -> str | None:
        """'left'/'right'/'front' if the cursor is near, else None."""
        if not self.isVisible():
            return None
        c = self._cursor()
        center = self._center()
        dx, dy = c.x() - center.x(), c.y() - center.y()
        radius = max(self.width(), self.height()) * 2.2
        if dx * dx + dy * dy > radius * radius:
            return None
        if abs(dx) < self.width() * 0.3:
            return "front"
        return "left" if dx < 0 else "right"

    def _follow_cursor(self) -> bool:
        side = self._cursor_side()
        if side in ("left", "right"):
            self._set_state(S.LOOK, "cursor nearby", side=side, follow=True)
            return True
        return False

    def _enter_look(self) -> None:
        self._play(f"look_{self.sd['side']}")
        self.sd.setdefault("hold", self.rng.uniform(1.2, 3.5))

    def _tick_look(self, now: float, dt: float) -> None:
        if self.sd.get("follow"):
            side = self._cursor_side()
            if side is None or side == "front":
                self.sd.setdefault("lost", now)
                if now - self.sd["lost"] > 0.8:
                    self._set_state(S.IDLE)
            else:
                self.sd.pop("lost", None)
                if side != self.sd["side"]:
                    self.sd["side"] = side
                    self._play(f"look_{side}")
            return
        if self._sleepy(now):
            return self._go_to_sleep("sleepy")
        if self._age(now) > self.sd["hold"]:
            if not self.sd.get("second") and self.rng.random() < 0.3:
                other = "left" if self.sd["side"] == "right" else "right"
                self._set_state(S.LOOK, side=other, second=True)
            else:
                self._set_state(S.IDLE)

    # -- sitting / standing up ----------------------------------------------
    def _enter_sit(self) -> None:
        self._play("sit")
        if not (self.sd.get("focus") or self.sd.get("then_sleep")):
            self.sd["until"] = self._now() + self.rng.uniform(30, 120)

    def _tick_sit(self, now: float, dt: float) -> None:
        if self.sd.get("focus"):
            return  # sitting quietly; _tick() ends focus when the timer runs out
        if self.sd.get("then_sleep"):
            if self._age(now) > 1.2:
                self._set_state(S.SLEEP, self.sd.get("why", "sleepy"),
                                why=self.sd.get("why", "sleepy"), manual=self.sd.get("manual", False))
            return
        if self.settings.quiet_mode:
            return self._set_state(S.STAND, "quiet mode")
        if self._focus_active(now):
            self.sd["focus"] = True
            return
        if self._sleepy(now):
            return self._set_state(S.SLEEP, "dozed off", why="sleepy")
        self._maybe_bubble(now)
        if now >= self.sd.get("until", 0):
            self._set_state(S.STAND, "done sitting")

    def _enter_stand(self) -> None:
        self._play("sit", reverse=True)

    def _tick_stand(self, now: float, dt: float) -> None:
        if not (self.player.done or self._age(now) > 2.0):
            return
        then = self.sd.get("then")
        if then == "startled":
            self._set_state(S.REACT, "woken by a click", kind="startled")
        elif then == "cheer":
            self._set_state(S.REACT, "focus done", kind="happy", hearts=2)
        else:
            self._set_state(S.IDLE)

    # -- sleeping ------------------------------------------------------------
    def _go_to_sleep(self, why: str, manual: bool = False) -> None:
        if self.state == S.SLEEP:
            if manual:
                self.sd.update(manual=True, why="manual", wake_at=None)
            return
        if self.state in (S.DRAG, S.FALL, S.LAND):
            return
        if self.state == S.SIT:
            self._set_state(S.SLEEP, why, why=why, manual=manual)
        else:
            self._set_state(S.SIT, why, then_sleep=True, why=why, manual=manual)

    def _enter_sleep(self) -> None:
        self._play("sleep")
        now = self._now()
        if self.sd.get("manual"):
            self.sd["why"] = "manual"
        nap = None if self.sd.get("why") in ("manual", "away") else now + self._minutes(self.rng.uniform(4, 10))
        self.sd.setdefault("wake_at", nap)
        self.sd["next_z"] = now + 0.6
        self.effects.bubble = None

    def _tick_sleep(self, now: float, dt: float) -> None:
        if now >= self.sd["next_z"]:
            self._fx("z")
            self.sd["next_z"] = now + self.rng.uniform(1.6, 2.4)
        wake_at = self.sd.get("wake_at")
        if wake_at is not None and now >= wake_at:
            self.wake("welcome back" if self.sd.get("why") == "welcome" else "rested")

    def wake(self, reason: str, then: str | None = None) -> None:
        if self.state == S.SIT and self.sd.get("then_sleep"):  # was just dozing off
            self._touch()
            self._set_state(S.STAND, f"woke: {reason}", then=then)
            return
        if self.state != S.SLEEP:
            return
        why = self.sd.get("why")
        self._touch()
        self._set_state(S.STAND, f"woke: {reason}", then=then)
        if self.settings.speech_bubbles and not self.settings.quiet_mode:
            if why == "welcome" and self.rng.random() < 0.7:
                self.say(self._pick_line("welcome_back"))
            elif reason == "rested" and self.rng.random() < 0.25:
                self.say(self._pick_line("wake"))

    # -- walking ---------------------------------------------------------------
    def _start_walk(self, back_home: bool = False) -> bool:
        if back_home:
            self._set_state(S.WALK, "heading home", phase="back", target=self.home_x)
            return True
        _, lo, hi, _ = self._ground(self._center())
        dist = self.rng.uniform(10, 32) * self.art_px
        dirs = [d for d in (-1, 1) if lo <= self.home_x + d * dist <= hi]
        if not dirs:
            return False
        target = self.home_x + self.rng.choice(dirs) * dist
        self._set_state(S.WALK, "a short stroll", phase="out", target=target)
        return True

    def _enter_walk(self) -> None:
        self._walk_anim()

    def _walk_anim(self) -> None:
        left = self.sd["target"] < self.foot.x()
        self._play("walk_left" if left else "walk", restart=False)

    def _tick_walk(self, now: float, dt: float) -> None:
        if self.settings.quiet_mode or self._focus_active(now):
            self.home_x = self.foot.x()  # stop right here; this is home now
            self._remember_position()
            return self._set_state(S.IDLE, "stopping")
        if self.sd["phase"] == "pause":
            if now >= self.sd["until"]:
                self.sd.update(phase="back", target=self.home_x)
                self._walk_anim()
            return
        target, x = self.sd["target"], self.foot.x()
        step = WALK_SPEED * self.art_px * dt
        if abs(target - x) <= step:
            self._set_foot(target, self.foot.y())
            if self.sd["phase"] == "out":  # pause and glance back home
                self.sd.update(phase="pause", until=now + self.rng.uniform(1.5, 4.0))
                self._play("look_left" if self.home_x < target else "look_right")
            else:
                self._set_state(S.IDLE, "home again")
            return
        self._set_foot(x + math.copysign(step, target - x), self.foot.y())

    # -- reactions -------------------------------------------------------------
    def _enter_react(self) -> None:
        kind = self.sd.get("kind", "happy")
        if kind == "happy":
            self._play("react")
            self._fx("heart", self.sd.get("hearts", 1))
            self._sound("react")
        elif kind == "curious":
            side = self._cursor_side()
            if side not in ("left", "right"):
                side = self.rng.choice(("left", "right"))
            self._play(f"look_{side}")
            self._fx("?")
        else:  # startled
            self._play("blink")
            self._fx("!")

    def _tick_react(self, now: float, dt: float) -> None:
        min_time = 1.3 if self.sd.get("kind") in ("curious", "startled") else 0.0
        if (self.player.done and self._age(now) >= min_time) or self._age(now) > 6.0:
            self._set_state(S.IDLE)

    def _enter_special(self) -> None:
        self._play("special")
        self._fx("spark", 4)
        self._sound("react")

    def _tick_special(self, now: float, dt: float) -> None:
        if self.player.done or self._age(now) > 8.0:
            self._set_state(S.IDLE)

    # -- drag, fall, land --------------------------------------------------------
    def _enter_drag(self) -> None:
        self._play("drag")

    def _tick_drag(self, now: float, dt: float) -> None:
        pass  # the mouse moves us; see drag_to()

    def _enter_fall(self) -> None:
        self._play("fall")
        self.sd["vy"] = 0.0

    def _tick_fall(self, now: float, dt: float) -> None:
        floor, lo, hi, _ = self._ground(self._center())
        x = min(max(self.foot.x(), lo), hi)
        y = self.foot.y()
        if y < floor:
            vy = min(self.sd["vy"] + GRAVITY * self.art_px * dt, MAX_FALL * self.art_px)
            self.sd["vy"] = vy
            y = min(y + vy * dt, floor)
        else:
            y = floor  # dropped onto the taskbar or below: step back up
        self._set_foot(x, y)
        if y >= floor:
            self._set_state(S.LAND, "landed")

    def _enter_land(self) -> None:
        self._play("land")
        self._sound("land")
        self.home_x = self.foot.x()
        self._remember_position()
        log.info("landed at foot=(%.0f, %.0f)", self.foot.x(), self.foot.y())

    def _tick_land(self, now: float, dt: float) -> None:
        if self.player.done or self._age(now) > 2.0:
            if self._focus_active(now):
                self._set_state(S.SIT, "back to focus", focus=True)
            else:
                self._set_state(S.IDLE)

    # ======================================================================
    # Input
    # ======================================================================
    def _touch(self) -> None:
        self.last_interaction = self._now()
        self._reroll_sleepiness()

    def mousePressEvent(self, e) -> None:
        log.debug("press %s at %s", e.button(), e.globalPosition().toPoint())
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.globalPosition().toPoint()
            self._grab = e.globalPosition() - QPointF(self.pos())
            self._touch()
        e.accept()

    def mouseMoveEvent(self, e) -> None:
        gp = e.globalPosition().toPoint()
        if self._press is not None and e.buttons() & Qt.MouseButton.LeftButton:
            if not self._dragging and (gp - self._press).manhattanLength() >= DRAG_THRESHOLD:
                self.begin_drag()
            if self._dragging:
                self.drag_to(gp)
        else:
            self._track_petting(gp)
        e.accept()

    def mouseReleaseEvent(self, e) -> None:
        log.debug("release %s at %s", e.button(), e.globalPosition().toPoint())
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self._dragging:
            self.end_drag()
        elif self._press is not None:
            self._click_timer.start()  # becomes on_click() unless a double-click follows
        self._press = None
        e.accept()

    def mouseDoubleClickEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            self._press = None
            self.on_double_click()
        e.accept()

    def enterEvent(self, _e) -> None:
        self._touch()
        if self.state == S.SLEEP and not self.sd.get("manual"):
            self.wake("hover")

    def leaveEvent(self, _e) -> None:
        self._pet_last_x, self._pet_dir = None, 0
        self._pet_flips.clear()

    def contextMenuEvent(self, e) -> None:
        self._touch()
        if self._menu is None:
            from menu import build_menu  # local import: menu imports nothing from us
            self._menu = build_menu(self, parent=self)
        self._menu.popup(e.globalPos())

    def _track_petting(self, gp: QPoint) -> None:
        """Rubbing the cursor back and forth over the knight = petting."""
        now = self._now()
        if self._pet_last_x is None:
            self._pet_last_x = gp.x()
            return
        dx = gp.x() - self._pet_last_x
        if abs(dx) < 3:
            return
        self._pet_last_x = gp.x()
        direction = 1 if dx > 0 else -1
        if self._pet_dir and direction != self._pet_dir:
            self._pet_flips.append(now)
        self._pet_dir = direction
        self._pet_flips = [t for t in self._pet_flips if now - t < 1.5]
        if len(self._pet_flips) >= 4 and now - self._last_petted > 4.0:
            self._last_petted = now
            self._pet_flips.clear()
            self.on_petted()

    # -- what the input means ----------------------------------------------------
    def begin_drag(self) -> None:
        self._dragging = True
        self._click_timer.stop()
        self._touch()
        self._set_state(S.DRAG, "picked up")
        self.raise_()

    def drag_to(self, gp: QPoint) -> None:
        top_left = QPointF(gp) - self._grab
        self._set_foot(top_left.x() + self.width() / 2, top_left.y() + self.height())

    def end_drag(self) -> None:
        self._dragging = False
        self._set_state(S.FALL, "dropped")

    def _busy(self) -> bool:
        return self.state in (S.DRAG, S.FALL, S.LAND, S.STAND)

    def on_click(self) -> None:
        self._touch()
        if self.state == S.SLEEP or (self.state == S.SIT and self.sd.get("then_sleep")):
            return self.wake("clicked", then="startled")
        if self._busy():
            return
        if self.settings.quiet_mode or self._focus_active():
            return self._fx("heart")  # no movement, just a little acknowledgement
        kind = "happy" if self.rng.random() < 0.7 else "curious"
        self._set_state(S.REACT, "clicked", kind=kind)

    def on_double_click(self) -> None:
        self._touch()
        if self.state == S.SLEEP:
            return self.wake("clicked", then="startled")
        if self._busy():
            return
        if self.settings.quiet_mode or self._focus_active():
            return self._fx("spark", 2)
        self._set_state(S.SPECIAL, "double-clicked")

    def on_petted(self) -> None:
        self._touch()
        if self.state == S.SLEEP and not self.sd.get("manual"):
            return self.wake("petted")
        if self._busy() or self.state == S.SLEEP:
            return
        if self.settings.quiet_mode or self._focus_active():
            return self._fx("heart")
        self._set_state(S.REACT, "petted", kind="happy", hearts=3)
        if self.settings.speech_bubbles and self.rng.random() < 0.35:
            self.say(self._pick_line("petted"))

    # ======================================================================
    # Bubbles, effects, sound
    # ======================================================================
    def _fx(self, kind: str, count: int = 1) -> None:
        if self.isVisible():
            self._follow_effects()
            self.effects.emit_effect(kind, count)
            self._retime()  # particles want the full frame rate

    def say(self, text: str) -> None:
        if not self.isVisible() or not text:
            return
        self._follow_effects()
        self.effects.say(text)
        self._retime()
        log.info("says: %s", text)

    def _maybe_bubble(self, now: float) -> None:
        if now < self._next_bubble:
            return
        if (not self.settings.speech_bubbles or self.settings.quiet_mode
                or self._focus_active(now) or self.effects.has_bubble()):
            self._next_bubble = now + 30.0 * self._scale
            return
        self.say(self._pick_line())
        self._next_bubble = now + self._bubble_delay()

    def _pick_line(self, category: str | None = None) -> str:
        lines = self._load_lines()  # re-read each time: edits to lines.json apply live
        if category is None:
            hour = time.localtime().tm_hour
            category = "idle"
            if (hour >= 22 or hour < 5) and lines.get("night") and self.rng.random() < 0.5:
                category = "night"
            elif 5 <= hour < 10 and lines.get("morning") and self.rng.random() < 0.4:
                category = "morning"
        pool = lines.get(category) or lines.get("idle") or ["..."]
        bag = self._line_bags.get(category)
        if not bag or not set(bag) <= set(pool):
            bag = list(pool)  # shuffle-bag: every line once before any repeats
            self.rng.shuffle(bag)
        line = bag.pop()
        self._line_bags[category] = bag
        return line

    def _sound(self, name: str) -> None:
        if not self.settings.sounds or winsound is None:
            return
        path = self.lib.sound_file(name)
        if path is None:
            return
        try:
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except RuntimeError as exc:
            log.debug("sound %s failed: %s", name, exc)

    # ======================================================================
    # Public API used by the menu and tray
    # ======================================================================
    def is_sleeping(self) -> bool:
        return self.state == S.SLEEP or (self.state == S.SIT and bool(self.sd.get("then_sleep")))

    def toggle_sleep(self) -> None:
        if self.is_sleeping():
            self.wake("menu")
        else:
            self._touch()
            self._go_to_sleep("menu", manual=True)

    def focus_remaining(self) -> float | None:
        if self._focus_end is None:
            return None
        return max(0.0, self._focus_end - self._now())

    def start_focus(self, minutes: float) -> None:
        self._focus_end = self._now() + minutes * 60.0 * self._scale
        self._touch()
        self.effects.bubble = None
        if self.state == S.SIT and not self.sd.get("then_sleep"):
            self.sd["focus"] = True
        elif self.state not in (S.DRAG, S.FALL, S.LAND):
            self._set_state(S.SIT, f"focus for {minutes:g} min", focus=True)
        if self.settings.speech_bubbles:
            self.say(self._pick_line("focus_start"))
        self._emit_status()

    def stop_focus(self) -> None:
        if self._focus_end is None:
            return
        self._focus_end = None
        self._emit_status()
        if self.state == S.SIT and self.sd.get("focus"):
            self._set_state(S.STAND, "focus stopped")

    def _finish_focus(self) -> None:
        self._focus_end = None
        self._emit_status()
        self._sound("chime")
        self.say(self._pick_line("focus_done"))  # shown even with bubbles off: you asked for it
        self._set_state(S.STAND, "focus done", then="cheer")

    def _emit_status(self) -> None:
        remaining = self.focus_remaining()
        text = f"Focus · {math.ceil(remaining / 60)} min left" if remaining is not None else ""
        self.setToolTip(text)
        self.statusChanged.emit(text)

    def set_size(self, size: str) -> None:
        if size in self.settings.size_px:
            self.settings.size = size
            self.request_save()
            self._rebuild()

    def set_quiet(self, on: bool) -> None:
        self.settings.quiet_mode = bool(on)
        self.request_save()
        self._touch()
        if not on:
            return
        self.effects.clear()
        if self.state == S.WALK:
            self.home_x = self.foot.x()
            self._remember_position()
            self._set_state(S.IDLE, "quiet mode")
        elif self.state in (S.SIT, S.SLEEP) and not self.sd.get("focus"):
            self._set_state(S.STAND, "quiet mode")
        elif self.state in (S.LOOK, S.BLINK, S.REACT, S.SPECIAL):
            self._set_state(S.IDLE, "quiet mode")

    def set_bubbles(self, on: bool) -> None:
        self.settings.speech_bubbles = bool(on)
        if not on:
            self.effects.bubble = None
        self.request_save()

    def set_sounds(self, on: bool) -> None:
        self.settings.sounds = bool(on)
        self.request_save()
        self._sound("react")  # a tiny preview when switched on

    def set_rest_when_away(self, on: bool) -> None:
        self.settings.rest_when_away = bool(on)
        self.request_save()

    def set_always_on_top(self, on: bool) -> None:
        self.settings.always_on_top = bool(on)
        self.request_save()
        visible = self.isVisible()
        # Changing window flags makes Qt re-apply them to the native window
        # (and hide it), so show it again and re-apply the click mask.
        self.setWindowFlags(self._window_flags())
        self.effects.set_on_top(on)
        if visible:
            self._mask = None
            self._set_foot(self.foot.x(), self.foot.y())
            self._apply_frame()  # mask first, then appear
            self.show()
            self._hook_screens()

    def autostart_enabled(self) -> bool:
        return settings_mod.autostart_enabled()

    def set_autostart(self, on: bool) -> None:
        settings_mod.set_autostart(bool(on))
        self.settings.start_with_windows = settings_mod.autostart_enabled()
        self.request_save()

    def toggle_visible(self) -> None:
        self.set_visible(not self.isVisible())

    def set_visible(self, visible: bool) -> None:
        if visible:
            self._mask = None
            self._ensure_on_screen()
            self._apply_frame()  # mask first, then appear
            self.show()
            self._hook_screens()
            self._last_tick = self._now()
            self._timer.start(self._interval())
        else:
            self._timer.stop()  # hidden = zero work
            self.effects.clear()
            self.hide()

    def open_lines_file(self) -> None:
        path = settings_mod.lines_path()
        try:
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(settings_mod.DEFAULT_LINES, indent=2), encoding="utf-8")
            if sys.platform == "win32":
                os.startfile(str(path))  # noqa: S606 - opens in the user's editor
        except OSError as exc:
            log.warning("could not open %s (%s)", path, exc)

    # ======================================================================
    # Persistence and shutdown
    # ======================================================================
    def _remember_position(self) -> None:
        self.settings.foot_x = round(self.home_x)
        self.settings.foot_y = round(self.foot.y())
        self.request_save()

    def request_save(self) -> None:
        self._save_timer.start()  # debounce: many changes -> one write

    def _save_now(self) -> None:
        settings_mod.save(self.settings)

    def shutdown(self) -> None:
        self._timer.stop()
        self._save_timer.stop()
        if not self._dragging and self.state != S.FALL:
            self._remember_position()
        self._save_timer.stop()
        self._save_now()
        self.effects.hide()
        log.info("bye")

    def closeEvent(self, e) -> None:
        # e.g. WM_CLOSE from outside: quit cleanly (aboutToQuit -> shutdown)
        e.accept()
        QApplication.quit()
