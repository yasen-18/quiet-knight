"""Quiet Knight: a small, calm desktop companion.

    python main.py                  run it
    python main.py --debug          also log to the console
    python main.py --fast           compress long timers (try sleep/bubbles quickly)
    python main.py --reset-position start in the bottom-right corner again
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys

from PySide6.QtCore import QLockFile, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

import settings as settings_mod
from pet import Pet
from sprites import SpriteLibrary
from tray import Tray

log = logging.getLogger("quietknight")


def parse_args(argv):
    ap = argparse.ArgumentParser(description="Quiet Knight desktop companion")
    ap.add_argument("--debug", action="store_true", help="verbose logging to the console")
    ap.add_argument("--fast", action="store_true", help="speed up long timers (for trying things out)")
    ap.add_argument("--reset-position", action="store_true", help="ignore the saved position")
    return ap.parse_args(argv)


def setup_logging(debug: bool) -> None:
    handlers: list[logging.Handler] = []
    try:
        folder = settings_mod.config_dir()
        folder.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(
            folder / "quietknight.log", maxBytes=256_000, backupCount=1, encoding="utf-8"))
    except OSError:
        pass
    if sys.stderr is not None:  # pythonw.exe / the windowed .exe have no console
        console = logging.StreamHandler()
        console.setLevel(logging.DEBUG if debug else logging.WARNING)
        handlers.append(console)
    logging.basicConfig(level=logging.DEBUG if debug else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")


def install_excepthook() -> None:
    """An exception inside a Qt slot shouldn't take the knight down with it."""
    def hook(exc_type, exc, tb):
        log.error("unhandled error", exc_info=(exc_type, exc, tb))
    sys.excepthook = hook


def apply_style(app: QApplication) -> None:
    """Fusion + a muted dark palette, so the menus match the mood."""
    app.setStyle("Fusion")
    pal = QPalette()
    colors = {
        QPalette.ColorRole.Window: (31, 35, 44),
        QPalette.ColorRole.WindowText: (214, 219, 229),
        QPalette.ColorRole.Base: (25, 28, 36),
        QPalette.ColorRole.AlternateBase: (36, 40, 50),
        QPalette.ColorRole.Text: (214, 219, 229),
        QPalette.ColorRole.Button: (40, 45, 56),
        QPalette.ColorRole.ButtonText: (214, 219, 229),
        QPalette.ColorRole.Highlight: (66, 82, 116),
        QPalette.ColorRole.HighlightedText: (242, 244, 248),
        QPalette.ColorRole.ToolTipBase: (31, 35, 44),
        QPalette.ColorRole.ToolTipText: (214, 219, 229),
        QPalette.ColorRole.Light: (56, 62, 76),
        QPalette.ColorRole.Mid: (46, 51, 63),
        QPalette.ColorRole.Dark: (20, 22, 28),
    }
    for role, rgb in colors.items():
        pal.setColor(role, QColor(*rgb))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.WindowText, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(105, 112, 128))
    app.setPalette(pal)


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    setup_logging(args.debug)
    install_excepthook()

    # Qt 6 is per-monitor DPI aware by default. PassThrough keeps fractional
    # scale factors (125%, 150%) exact instead of rounding them, which lets
    # the renderer pick an integer number of *device* pixels per art pixel.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Quiet Knight")
    app.setQuitOnLastWindowClosed(False)  # hiding the knight must not quit; the tray stays
    apply_style(app)

    # One knight at a time. Stale locks from a crash are detected by PID;
    # staleLockTime 0 stops Qt from treating a long-running knight as stale.
    lock = QLockFile(str(settings_mod.config_dir() / "instance.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(200):
        log.info("another Quiet Knight is already running; exiting")
        return 0

    s = settings_mod.load()
    if args.reset_position:
        s.foot_x = s.foot_y = None
    lib = SpriteLibrary(settings_mod.asset_dirs())
    log.info("animations: %s", ", ".join(f"{n} ({lib.get(n).source})" for n in lib.names()))

    pet = Pet(s, lib, fast=args.fast)
    app.setWindowIcon(pet.app_icon())
    tray = Tray(pet) if QSystemTrayIcon.isSystemTrayAvailable() else None
    log.info("tray icon: %s", "shown" if tray else "no system tray available; right-click the knight instead")
    app.aboutToQuit.connect(pet.shutdown)
    if tray is not None:
        app.aboutToQuit.connect(tray.hide)
    pet.start()

    code = app.exec()
    lock.unlock()
    return code


if __name__ == "__main__":
    sys.exit(main())
