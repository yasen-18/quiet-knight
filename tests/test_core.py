"""Headless tests: asset loading + fallbacks, settings I/O, and the state machine.

    python -m unittest discover -s tests -v

Runs on Qt's offscreen platform with a fake clock, so nothing appears on
screen and "five minutes" takes milliseconds.
"""
from __future__ import annotations

import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, QPointF  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

import settings as settings_mod  # noqa: E402
from pet import S, AnimPlayer, Pet  # noqa: E402
from sprites import REQUIRED, FrameRenderer, SpriteLibrary  # noqa: E402

ASSETS = ROOT / "assets"


class TempDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="qk-test-"))
        self._old_home = os.environ.get("QUIET_KNIGHT_HOME")
        os.environ["QUIET_KNIGHT_HOME"] = str(self.tmp / "home")

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("QUIET_KNIGHT_HOME", None)
        else:
            os.environ["QUIET_KNIGHT_HOME"] = self._old_home
        shutil.rmtree(self.tmp, ignore_errors=True)


# --------------------------------------------------------------------------
class SpriteTests(TempDirTest):
    def test_placeholder_assets_are_complete(self):
        lib = SpriteLibrary([ASSETS])
        for name in REQUIRED + ("special",):
            anim = lib.get(name)
            self.assertTrue(anim.frames, name)
            self.assertNotIn(name, lib.fallbacks, f"{name} should be real art, not a fallback")
        self.assertEqual(lib.fallbacks.get("walk_left"), "~walk")  # mirrored at load time
        self.assertEqual(lib.canvas_size(), (32, 40))

    def test_missing_animations_fall_back(self):
        d = self.tmp / "assets"
        d.mkdir()
        for f in ("idle.png", "idle.json", "look_right.png", "look_right.json"):
            shutil.copy(ASSETS / f, d / f)
        lib = SpriteLibrary([d])
        idle = lib.get("idle")
        self.assertIs(lib.get("walk").frames, idle.frames)        # walk -> idle
        self.assertEqual(lib.fallbacks["look_left"], "~look_right")  # mirrored
        self.assertFalse(lib.get("blink").loop)                   # fallback keeps its own loop rule
        self.assertTrue(lib.get("sleep").loop)
        self.assertIs(lib.get("does-not-exist").frames, idle.frames)

    def test_corrupt_files_never_crash(self):
        d = self.tmp / "assets"
        d.mkdir()
        (d / "idle.png").write_bytes(b"definitely not a png")
        (d / "idle.json").write_text("{ broken json", encoding="utf-8")
        (d / "walk.json").write_text('{"frames": "many", "fps": "fast"}', encoding="utf-8")
        shutil.copy(ASSETS / "walk.png", d / "walk.png")
        (d / "animations.json").write_text("[1, 2, 3]", encoding="utf-8")
        lib = SpriteLibrary([d])
        self.assertIn("emergency", lib.get("idle").source)  # code-drawn last resort
        self.assertTrue(lib.get("walk").frames)             # bad numbers -> inferred

    def test_numbered_frames_and_folder_meta(self):
        d = self.tmp / "assets"
        sheet = SpriteLibrary([ASSETS]).get("walk")
        (d / "walk").mkdir(parents=True)
        for i, img in enumerate(sheet.frames):  # walk/walk_0.png ... walk_3.png
            img.save(str(d / "walk" / f"walk_{i}.png"))
        (d / "walk" / "walk.json").write_text('{"fps": 4}', encoding="utf-8")
        idle = SpriteLibrary([ASSETS]).get("idle")
        for i, img in enumerate(idle.frames):   # idle_0.png ... directly in assets/
            img.save(str(d / f"idle_{i}.png"))
        img.save(str(d / "idle_10.png"))        # natural sort: 10 comes after 3
        lib = SpriteLibrary([d])
        self.assertEqual(len(lib.get("walk").frames), 4)
        self.assertEqual(lib.get("walk").frame_ms, [250] * 4)
        self.assertEqual(len(lib.get("idle").frames), 5)
        self.assertNotIn("walk", lib.fallbacks)

    def test_sheet_without_json_assumes_square_frames(self):
        d = self.tmp / "assets"
        d.mkdir()
        src = SpriteLibrary([ASSETS]).get("idle").frames[0].copy(0, 8, 32, 32)
        from PySide6.QtGui import QImage, QPainter
        sheet = QImage(96, 32, QImage.Format.Format_ARGB32)
        sheet.fill(0)
        p = QPainter(sheet)
        for i in range(3):
            p.drawImage(i * 32, 0, src)
        p.end()
        sheet.save(str(d / "idle.png"))
        self.assertEqual(len(SpriteLibrary([d]).get("idle").frames), 3)

    def test_manifest_overrides_sidecar(self):
        d = self.tmp / "assets"
        shutil.copytree(ASSETS, d)
        (d / "animations.json").write_text(json.dumps(
            {"animations": {"idle": {"fps": 2, "loop": True}, "wave": {"sheet": "react.png", "frames": 6,
                                                                       "frame_width": 32, "frame_height": 40}}}),
            encoding="utf-8")
        lib = SpriteLibrary([d])
        self.assertEqual(lib.get("idle").frame_ms, [500] * 4)
        self.assertEqual(len(lib.get("wave").frames), 6)  # extra animations are allowed

    def test_renderer_crisp_integer_scale_and_mask(self):
        lib = SpriteLibrary([ASSETS])
        for dpr in (1.0, 1.25, 1.5, 2.0):
            r = FrameRenderer(lib, 4, dpr)
            rf = r.frame(lib.get("idle"), 0)
            self.assertEqual(rf.pixmap.width(), 32 * 4)          # whole device pixels
            self.assertAlmostEqual(rf.pixmap.devicePixelRatio(), dpr)
            box = rf.mask.boundingRect()
            self.assertGreater(box.width(), 0)
            self.assertLessEqual(box.right(), r.logical_w)
            self.assertLessEqual(box.bottom(), r.logical_h)
            # the transparent top-left corner is never clickable
            self.assertFalse(rf.mask.contains(QPoint(1, 1)))


# --------------------------------------------------------------------------
class SettingsTests(TempDirTest):
    def test_defaults_when_missing(self):
        s = settings_mod.load()
        self.assertEqual(s.size, "medium")
        self.assertIsNone(s.foot_x)

    def test_round_trip(self):
        s = settings_mod.Settings(foot_x=1234, foot_y=1040, size="large", sounds=True)
        self.assertTrue(settings_mod.save(s))
        t = settings_mod.load()
        self.assertEqual((t.foot_x, t.foot_y, t.size, t.sounds), (1234, 1040, "large", True))

    def test_corrupt_file_is_backed_up(self):
        path = settings_mod.settings_path()
        path.parent.mkdir(parents=True)
        path.write_text("{ nope", encoding="utf-8")
        s = settings_mod.load()
        self.assertEqual(s.size, "medium")
        self.assertTrue(path.with_suffix(".bad.json").exists())

    def test_bad_values_are_sanitised(self):
        path = settings_mod.settings_path()
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"size": "gigantic", "fps": 999, "sounds": "yes",
                                    "bubble_every_minutes": [30, 5], "foot_x": "abc",
                                    "unknown": 1}), encoding="utf-8")
        s = settings_mod.load()
        self.assertEqual(s.size, "medium")
        self.assertEqual(s.fps, 30)
        self.assertFalse(s.sounds)
        self.assertEqual(s.bubble_every_minutes, [30.0, 30.0])
        self.assertIsNone(s.foot_x)

    def test_lines_fallback_and_merge(self):
        lines = settings_mod.load_lines()
        self.assertTrue(lines["idle"])
        self.assertTrue(lines["focus_done"])

    def test_lines_go_to_settings_folder_when_app_folder_is_read_only(self):
        app = self.tmp / "app"
        app.mkdir()
        old_app_dir, old_can_write = settings_mod.app_dir, settings_mod._can_write
        try:
            settings_mod.app_dir = lambda: app
            self.assertTrue(settings_mod._can_write(app))  # the real probe, on a writable dir
            self.assertEqual(settings_mod.lines_path(), app / "lines.json")
            settings_mod._can_write = lambda folder: False  # e.g. C:\Program Files
            self.assertEqual(settings_mod.lines_path(), settings_mod.config_dir() / "lines.json")
            # a user-edited file in the settings folder is then picked up
            settings_mod.config_dir().mkdir(parents=True, exist_ok=True)
            (settings_mod.config_dir() / "lines.json").write_text('{"idle": ["custom line"]}', encoding="utf-8")
            self.assertEqual(settings_mod.load_lines()["idle"], ["custom line"])
            self.assertEqual(list(app.iterdir()), [])  # the probe left nothing behind
        finally:
            settings_mod.app_dir, settings_mod._can_write = old_app_dir, old_can_write

    def test_my_assets_comes_before_the_default_art(self):
        app = self.tmp / "app"
        for d in ("my_assets", "assets"):
            (app / d).mkdir(parents=True)
        old_app, old_bundle = settings_mod.app_dir, settings_mod.bundle_dir
        try:
            settings_mod.app_dir = settings_mod.bundle_dir = lambda: app
            self.assertEqual(settings_mod.asset_dirs(), [app / "my_assets", app / "assets"])
            (app / "my_assets").rmdir()
            self.assertEqual(settings_mod.asset_dirs(), [app / "assets"])  # missing folders are skipped
        finally:
            settings_mod.app_dir, settings_mod.bundle_dir = old_app, old_bundle

    def test_launch_command_points_at_main(self):
        cmd = settings_mod.launch_command()
        self.assertIn("main.py", cmd)
        self.assertTrue(cmd.startswith('"'))


# --------------------------------------------------------------------------
class AnimPlayerTests(unittest.TestCase):
    def test_intro_then_loop_and_reverse(self):
        lib = SpriteLibrary([ASSETS])
        sit = lib.get("sit")  # 4 frames, loop_from 2
        p = AnimPlayer()
        p.play(sit)
        seen = []
        for _ in range(60):
            p.advance(100)
            seen.append(p.index)
        self.assertEqual(seen[:3], [0, 1, 2])   # 120 ms intro frames
        self.assertNotIn(0, seen[5:])           # never back into the intro
        self.assertFalse(p.done)
        p.play(sit, reverse=True)
        self.assertEqual(p.order, [2, 1, 0])    # stand up: back out of the intro
        p.advance(2000)
        self.assertTrue(p.done)


# --------------------------------------------------------------------------
class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class PetTests(TempDirTest):
    def make_pet(self, **settings_kw):
        kw = dict(sleep_after_minutes=1.0, away_after_minutes=30.0, bubble_every_minutes=[100, 200])
        kw.update(settings_kw)
        s = settings_mod.Settings(**kw)
        self.clock = FakeClock()
        self.cursor = QPoint(-5000, -5000)      # far away unless a test moves it
        self.idle = 0.0
        pet = Pet(s, SpriteLibrary([ASSETS]), clock=self.clock, rng=random.Random(7),
                  cursor=lambda: self.cursor, idle_seconds=lambda: self.idle,
                  lines_loader=lambda: settings_mod.DEFAULT_LINES)
        pet.start()
        self.addCleanup(pet.effects.close)
        self.addCleanup(pet.hide)  # (not close(): that quits the app)
        self.screen = QGuiApplication.primaryScreen().availableGeometry()
        return pet

    def run_for(self, pet, seconds, step=0.1):
        for _ in range(int(seconds / step)):
            self.clock.t += step
            pet._tick()

    def floor(self):
        return self.screen.bottom() + 1

    def test_starts_bottom_right_on_the_floor(self):
        pet = self.make_pet()
        self.assertEqual(pet.foot.y(), self.floor())
        self.assertEqual(pet.y() + pet.height(), self.floor())
        self.assertGreater(pet.foot.x(), self.screen.center().x())
        self.assertLessEqual(pet.x() + pet.width(), self.screen.right() + 1)

    def test_falls_asleep_then_wakes_on_hover(self):
        pet = self.make_pet()
        self.run_for(pet, 75)
        self.assertEqual(pet.state, S.SLEEP)
        self.assertTrue(pet.effects.particles, "floating z's while asleep")
        pet.enterEvent(None)
        self.assertEqual(pet.state, S.STAND)
        self.run_for(pet, 1)
        self.assertIn(pet.state, (S.IDLE, S.BLINK, S.LOOK))

    def test_manual_sleep_ignores_hover_but_wakes_on_click(self):
        pet = self.make_pet()
        pet.toggle_sleep()
        self.run_for(pet, 2)
        self.assertEqual(pet.state, S.SLEEP)
        pet.enterEvent(None)
        self.assertEqual(pet.state, S.SLEEP)
        pet.on_click()
        self.run_for(pet, 0.6)
        self.assertEqual(pet.state, S.REACT)  # startled "!"
        self.run_for(pet, 2)
        self.assertEqual(pet.state, S.IDLE)

    def test_drag_and_drop_falls_to_the_floor(self):
        pet = self.make_pet()
        start = pet.pos()
        pet._grab = QPointF(pet.width() / 2, pet.height() / 2)
        pet.begin_drag()
        target = QPoint(self.screen.center().x(), self.screen.top() + 150)
        pet.drag_to(target)
        self.assertEqual(pet.state, S.DRAG)
        self.assertLess(pet.foot.y(), self.floor() - 100)
        pet.end_drag()
        self.run_for(pet, 2.0, step=0.016)
        self.assertEqual(pet.foot.y(), self.floor())
        self.assertAlmostEqual(pet.foot.x(), target.x(), delta=1)
        self.assertNotEqual(pet.pos(), start)
        self.assertEqual(pet.home_x, pet.foot.x())
        pet._save_now()
        saved = settings_mod.load()
        self.assertEqual((saved.foot_x, saved.foot_y), (round(pet.foot.x()), self.floor()))

    def test_drop_off_screen_is_clamped(self):
        pet = self.make_pet()
        pet._grab = QPointF(0, 0)
        pet.begin_drag()
        pet.drag_to(QPoint(self.screen.right() + 500, self.screen.bottom() + 300))
        pet.end_drag()
        self.run_for(pet, 1.0, step=0.016)
        self.assertLessEqual(pet.x() + pet.width(), self.screen.right() + 1)
        self.assertEqual(pet.foot.y(), self.floor())

    def test_walk_goes_out_and_returns_home(self):
        pet = self.make_pet()
        home = pet.home_x
        self.assertTrue(pet._start_walk())
        far = 0.0
        for _ in range(400):
            self.clock.t += 0.083
            pet._tick()
            far = max(far, abs(pet.foot.x() - home))
            if pet.state != S.WALK:
                break
        self.assertGreater(far, 20)
        self.assertEqual(pet.state, S.IDLE)
        self.assertAlmostEqual(pet.foot.x(), home, delta=0.5)

    def test_click_reacts_and_double_click_bows(self):
        pet = self.make_pet()
        pet.on_click()
        self.assertEqual(pet.state, S.REACT)
        self.run_for(pet, 3)
        pet.on_double_click()
        self.assertEqual(pet.state, S.SPECIAL)
        self.assertEqual(pet.player.anim.name, "special")

    def test_petting_is_detected(self):
        pet = self.make_pet()
        y = pet.y() + 40
        for i in range(12):
            self.clock.t += 0.05
            pet._track_petting(QPoint(pet.x() + (30 if i % 2 else 60), y))
        self.assertEqual(pet.state, S.REACT)

    def test_looks_toward_a_nearby_cursor(self):
        pet = self.make_pet()
        self.cursor = QPoint(int(pet.foot.x()) - 120, pet.y() + 30)
        self.run_for(pet, 0.3)
        self.assertEqual((pet.state, pet.sd.get("side")), (S.LOOK, "left"))
        self.cursor = QPoint(-5000, -5000)
        self.run_for(pet, 1.5)
        self.assertNotEqual(pet.state, S.LOOK)

    def test_quiet_mode_only_breathes(self):
        pet = self.make_pet(quiet_mode=True)
        states = set()
        for _ in range(3000):
            self.clock.t += 0.1
            pet._tick()
            states.add(pet.state)
        self.assertEqual(states, {S.IDLE})

    def test_rests_when_user_is_away_and_welcomes_back(self):
        pet = self.make_pet(sleep_after_minutes=600)
        self.idle = 31 * 60
        self.run_for(pet, 5)
        self.assertEqual(pet.state, S.SLEEP)
        self.assertEqual(pet.sd.get("why"), "away")
        self.run_for(pet, 600)
        self.assertEqual(pet.state, S.SLEEP)  # no napping timer while you're away
        self.idle = 0.5
        self.run_for(pet, 6)
        self.assertNotEqual(pet.state, S.SLEEP)

    def test_focus_buddy(self):
        pet = self.make_pet()
        pet.start_focus(1)
        self.assertEqual(pet.state, S.SIT)
        self.run_for(pet, 30)
        self.assertEqual(pet.state, S.SIT)     # stays put, doesn't doze off
        self.assertAlmostEqual(pet.focus_remaining(), 30, delta=0.5)
        self.run_for(pet, 31)
        self.assertIsNone(pet.focus_remaining())
        self.assertIn(pet.state, (S.STAND, S.REACT, S.IDLE))

    def test_scale_change_keeps_feet_on_the_floor(self):
        pet = self.make_pet()
        x = pet.foot.x()
        h = pet.height()
        pet.set_size("large")
        self.assertGreater(pet.height(), h)
        self.assertEqual(pet.y() + pet.height(), self.floor())
        self.assertAlmostEqual(pet.foot.x(), x, delta=pet.width())

    def test_saved_offscreen_position_is_recovered(self):
        pet = self.make_pet(foot_x=99999, foot_y=99999)
        self.assertTrue(self.screen.contains(pet.geometry().center()))
        pet.foot = QPointF(self.screen.right() + 400, 5)  # e.g. resolution got smaller
        pet._ensure_on_screen()
        self.assertLessEqual(pet.x() + pet.width(), self.screen.right() + 1)
        self.assertEqual(pet.foot.y(), self.floor())

    def test_behaviour_variety_over_an_hour(self):
        pet = self.make_pet(sleep_after_minutes=5)
        seen = set()
        for _ in range(36000):
            self.clock.t += 0.1
            pet._tick()
            seen.add(pet.state)
            if pet.state == S.SLEEP and self.rng_wake(pet):
                pet.enterEvent(None)
        self.assertTrue({S.IDLE, S.BLINK, S.LOOK, S.SIT, S.SLEEP, S.WALK} <= seen, seen)

    @staticmethod
    def rng_wake(pet):
        return pet._age(pet._now()) > 120


if __name__ == "__main__":
    unittest.main()
