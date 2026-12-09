"""The saved UI language must reach native Qt chrome at startup and on switch.

The web page learns its language through ``PreferencesBridge.i18nCatalog`` only
after boot, which is too late for window titles, the macOS menu bar and the
desktop pet's quick-action card. These tests exercise the startup reader and the
``languageChanged`` signal that retranslates those surfaces.
"""

import json

import pytest
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QWidget

from fireflyccw import i18n, menu_bar
from fireflyccw.preferences import PreferencesBridge


@pytest.fixture(autouse=True)
def _isolate_i18n_state():
    """Restore the module's process-global state around every test."""
    saved_language = i18n._language
    saved_catalog = i18n._catalog
    saved_missing = list(i18n._missing)
    saved_seen = set(i18n._missing_seen)
    yield
    i18n._language = saved_language
    i18n._catalog = saved_catalog
    i18n._missing[:] = saved_missing
    i18n._missing_seen.clear()
    i18n._missing_seen.update(saved_seen)


class _FakePet:
    def __init__(self):
        self.visible = True

    def isVisible(self):
        return self.visible

    def hide(self):
        self.visible = False

    def show(self):
        self.visible = True


class _FakeConversation(QObject):
    def __init__(self, preferences):
        super().__init__()
        self.preferences = preferences

    def reveal(self):
        pass


def _seed_language(root, code):
    settings = QSettings(str(root / "preferences.ini"), QSettings.Format.IniFormat)
    settings.setValue("ui_language", code)
    settings.sync()
    assert settings.status() == QSettings.Status.NoError


def _install_menu(tmp_path, code):
    _seed_language(tmp_path, code)
    assert i18n.apply_saved_language(tmp_path / "preferences.ini") == code
    bridge = PreferencesBridge(None, root=tmp_path)
    conversation = _FakeConversation(bridge)
    icon = menu_bar.install_menu_bar(conversation=conversation, pet=_FakePet(), app=None)
    assert icon is not None
    return icon, bridge, conversation


@pytest.fixture(autouse=True)
def _menu_bar_available(monkeypatch):
    monkeypatch.setattr(menu_bar, "is_menu_bar_supported", lambda: True)


def test_saved_english_builds_english_menu_bar(qapp, tmp_path):
    icon, _bridge, _conversation = _install_menu(tmp_path, "en-US")
    try:
        assert icon.tray.toolTip() == "FireFlyCCW"
        assert icon.open_action.text() == "Open main window"
        assert icon.pet_action.text() == "Hide desktop character"
        assert icon.quit_action.text() == "Quit FireFlyCCW"
    finally:
        icon.close()


def test_language_switch_retranslates_menu_bar(qapp, tmp_path):
    icon, bridge, _conversation = _install_menu(tmp_path, "en-US")
    try:
        assert json.loads(bridge.setValue("ui_language", "zh-CN"))["ok"] is True
        assert i18n.current_language() == "zh-CN"
        assert icon.tray.toolTip() == "FireFlyCCW"
        assert icon.open_action.text() == "打开主窗口"
        assert icon.pet_action.text() == "隐藏桌面角色"
        assert icon.quit_action.text() == "退出 FireFlyCCW"
    finally:
        icon.close()


def test_chinese_seed_stays_chinese(qapp, tmp_path):
    icon, _bridge, _conversation = _install_menu(tmp_path, "zh-CN")
    try:
        assert icon.open_action.text() == "打开主窗口"
        assert icon.pet_action.text() == "隐藏桌面角色"
        assert icon.quit_action.text() == "退出 FireFlyCCW"
    finally:
        icon.close()


def test_unsupported_seed_falls_back_to_chinese(qapp, tmp_path):
    _seed_language(tmp_path, "klingon")
    assert i18n.apply_saved_language(tmp_path / "preferences.ini") == "zh-CN"


class _PetOwner(QWidget):
    conversation_requested = Signal()

    def __init__(self, conversation=None):
        super().__init__()
        self.conversation_window = conversation
        self.current_mood = "idle"
        self.ready = True
        self.always_on_top = True
        self.mirror_mode = "auto"

    def width(self):  # noqa: N802 - matches the Qt API used by the menu
        return 430


def _pet_menu(bridge):
    from fireflyccw.desktop import FireflyDesktopMenu

    owner = _PetOwner(_FakeConversation(bridge))
    menu = FireflyDesktopMenu(owner, theme="dark")
    return owner, menu


def test_pet_menu_follows_language_switch(qapp, tmp_path):
    _seed_language(tmp_path, "en-US")
    assert i18n.apply_saved_language(tmp_path / "preferences.ini") == "en-US"
    bridge = PreferencesBridge(None, root=tmp_path)
    owner, menu = _pet_menu(bridge)
    try:
        assert menu.primary_btn.text() == "Open chat"
        assert menu.name_label.text() == "Firefly"
        assert menu.companion_btn.text() == "Screen companion"
        assert [label.text() for label, _title in menu.section_labels] == ["Expressions", "Actions"]
        assert menu.theme_title.text() == "Theme"
        assert menu.mirror_buttons["auto"].text() == "Auto"
        assert menu.top_btn.text() == "Pin"
        assert menu.quit_btn.text() == "Quit"

        assert json.loads(bridge.setValue("ui_language", "zh-CN"))["ok"] is True
        assert menu.primary_btn.text() == "打开对话"
        assert menu.name_label.text() == "流萤"
        assert menu.companion_btn.text() == "屏幕陪伴"
        assert [label.text() for label, _title in menu.section_labels] == ["表情", "动作"]
        assert menu.theme_title.text() == "主题"
        assert menu.mirror_buttons["auto"].text() == "自动"
        assert menu.top_btn.text() == "置顶"
        assert menu.quit_btn.text() == "退出"
    finally:
        menu.close()
        owner.close()
        owner.deleteLater()
        bridge.deleteLater()
