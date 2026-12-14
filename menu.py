"""The right-click menu. The tray icon uses the same builder (plus Show/Hide).

Check marks are refreshed every time the menu opens, so the pet's window
menu and the tray menu never disagree.
"""
from __future__ import annotations

import math

from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QApplication, QMenu

SIZES = (("small", "Small"), ("medium", "Medium"), ("large", "Large"))
FOCUS_MINUTES = (15, 25, 50)


def _check(menu: QMenu, text: str, slot):
    action = menu.addAction(text)
    action.setCheckable(True)
    action.triggered.connect(slot)  # triggered(bool) -> slot(checked)
    return action


def build_menu(pet, parent=None, for_tray: bool = False) -> QMenu:
    menu = QMenu(parent)

    show = None
    if for_tray:
        show = menu.addAction("Hide knight")
        show.triggered.connect(pet.toggle_visible)
        menu.addSeparator()

    sleep = menu.addAction("Sleep")
    sleep.triggered.connect(pet.toggle_sleep)

    focus = menu.addMenu("Focus buddy")
    focus_starts = []
    for minutes in FOCUS_MINUTES:
        a = focus.addAction(f"{minutes} minutes")
        a.triggered.connect(lambda _checked=False, m=minutes: pet.start_focus(m))
        focus_starts.append(a)
    focus.addSeparator()
    focus_stop = focus.addAction("Stop")
    focus_stop.triggered.connect(pet.stop_focus)

    menu.addSeparator()
    scale = menu.addMenu("Scale")
    group = QActionGroup(scale)
    group.setExclusive(True)
    size_actions = {}
    for key, label in SIZES:
        a = scale.addAction(label)
        a.setCheckable(True)
        group.addAction(a)
        a.triggered.connect(lambda _checked=False, k=key: pet.set_size(k))
        size_actions[key] = a

    quiet = _check(menu, "Quiet mode", pet.set_quiet)
    bubbles = _check(menu, "Speech bubbles", pet.set_bubbles)
    sounds = _check(menu, "Sounds", pet.set_sounds)
    away = _check(menu, "Rest when I'm away", pet.set_rest_when_away)
    menu.addSeparator()
    on_top = _check(menu, "Always on top", pet.set_always_on_top)
    autostart = _check(menu, "Start with Windows", pet.set_autostart)
    menu.addSeparator()
    menu.addAction("Edit lines…").triggered.connect(pet.open_lines_file)
    menu.addSeparator()
    menu.addAction("Quit").triggered.connect(QApplication.quit)

    def refresh() -> None:
        s = pet.settings
        visible = pet.isVisible()
        if show is not None:
            show.setText("Hide knight" if visible else "Show knight")
        sleep.setText("Wake" if pet.is_sleeping() else "Sleep")
        sleep.setEnabled(visible)
        remaining = pet.focus_remaining()
        focus.setTitle(f"Focus buddy · {math.ceil(remaining / 60)} min left"
                       if remaining is not None else "Focus buddy")
        for a in focus_starts:
            a.setEnabled(remaining is None and visible)
        focus_stop.setEnabled(remaining is not None)
        for key, a in size_actions.items():
            a.setChecked(s.size == key)
        quiet.setChecked(s.quiet_mode)
        bubbles.setChecked(s.speech_bubbles)
        sounds.setChecked(s.sounds)
        away.setChecked(s.rest_when_away)
        on_top.setChecked(s.always_on_top)
        autostart.setChecked(pet.autostart_enabled())

    menu.aboutToShow.connect(refresh)
    refresh()
    return menu
