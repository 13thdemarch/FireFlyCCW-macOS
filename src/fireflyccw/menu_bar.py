"""macOS menu-bar (system tray) integration for the desktop app.

The rest of the application never constructs a tray icon: this module is only
imported from the desktop entry point and only installs a menu bar on macOS
when the platform reports one as available.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from fireflyccw import platform_support
from fireflyccw.i18n import tr

logger = logging.getLogger(__name__)


def is_menu_bar_supported() -> bool:
    """Return whether this process should install a menu-bar icon."""
    return sys.platform == "darwin" and QSystemTrayIcon.isSystemTrayAvailable()


class MenuBarIcon:
    """A menu-bar icon whose menu drives the existing windows and app loop."""

    def __init__(
        self,
        *,
        conversation=None,
        pet=None,
        app=None,
        parent=None,
        preferences=None,
        icon_path: Path | None = None,
    ):
        self.conversation = conversation
        self.pet = pet
        self.app = app
        self.tray = QSystemTrayIcon(
            QIcon(str(icon_path or platform_support.app_icon_path())),
            parent,
        )
        self.menu = QMenu()
        self.open_action = self.menu.addAction("")
        self.open_action.triggered.connect(self.open_main_window)
        self.pet_action = self.menu.addAction("")
        self.pet_action.triggered.connect(self.toggle_pet)
        self.menu.addSeparator()
        self.quit_action = self.menu.addAction("")
        self.quit_action.triggered.connect(self.quit)
        self.menu.aboutToShow.connect(self.refresh)
        self.tray.setContextMenu(self.menu)
        if preferences is not None:
            preferences.languageChanged.connect(self.retranslate)
        self.retranslate()
        self.tray.show()

    def retranslate(self) -> None:
        """Re-apply the active language to every menu-bar surface."""
        self.tray.setToolTip(tr("FireFlyCCW"))
        self.open_action.setText(tr("打开主窗口"))
        self.quit_action.setText(tr("退出 FireFlyCCW"))
        self.refresh()

    def refresh(self) -> None:
        """Sync the pet action with the desktop pet's current visibility."""
        self.pet_action.setEnabled(self.pet is not None)
        visible = bool(self.pet is not None and self.pet.isVisible())
        self.pet_action.setText(tr("隐藏桌面角色") if visible else tr("显示桌面角色"))

    def open_main_window(self) -> None:
        if self.conversation is not None:
            self.conversation.reveal()

    def toggle_pet(self) -> None:
        if self.pet is None:
            return
        if self.pet.isVisible():
            self.pet.hide()
        else:
            self.pet.show()
        self.refresh()

    def quit(self) -> None:
        if self.app is not None:
            self.app.quit()
            return
        from PySide6.QtWidgets import QApplication

        instance = QApplication.instance()
        if instance is not None:
            instance.quit()

    def close(self) -> None:
        try:
            self.tray.hide()
            self.tray.deleteLater()
        except RuntimeError:
            pass


def install_menu_bar(*, conversation=None, pet=None, app=None, preferences=None, icon_path: Path | None = None):
    """Install the macOS menu-bar icon, or return None when unsupported."""
    if not is_menu_bar_supported():
        return None
    try:
        return MenuBarIcon(
            conversation=conversation,
            pet=pet,
            app=app,
            preferences=preferences if preferences is not None else getattr(conversation, "preferences", None),
            icon_path=icon_path,
        )
    except (RuntimeError, OSError):
        logger.warning("Could not install the macOS menu-bar icon", exc_info=True)
        return None
