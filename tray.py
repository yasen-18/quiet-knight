"""System tray icon: left-click shows/hides the knight, right-click opens the
same menu as the knight itself."""
from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QSystemTrayIcon

from menu import build_menu


class Tray(QObject):
    def __init__(self, pet):
        super().__init__(pet)
        self.pet = pet
        self.icon = QSystemTrayIcon(pet.app_icon(), self)
        self.menu = build_menu(pet, for_tray=True)  # keep a reference: the tray doesn't own it
        self.icon.setContextMenu(self.menu)
        self.icon.setToolTip("Quiet Knight")
        self.icon.activated.connect(self._activated)
        pet.statusChanged.connect(self._status)
        self.icon.show()

    def _activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:  # plain left click
            self.pet.toggle_visible()

    def _status(self, text: str) -> None:
        self.icon.setToolTip(f"Quiet Knight · {text}" if text else "Quiet Knight")

    def hide(self) -> None:
        self.icon.hide()
