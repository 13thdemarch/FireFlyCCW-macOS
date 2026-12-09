from __future__ import annotations

import sys

import pytest
from PySide6.QtCore import QObject

from fireflyccw import menu_bar
from fireflyccw.conversation.window import ConversationBridge


def test_session_payload_carries_platform(tmp_path, qapp):
    owner = QObject()
    bridge = ConversationBridge(owner, root=tmp_path / "data")
    try:
        assert bridge.payload()["platform"] == sys.platform
    finally:
        bridge.stop_memory()
        bridge.store.close()
        owner.deleteLater()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS menu-bar integration")
def test_menu_bar_actions_drive_existing_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        menu_bar.QSystemTrayIcon,
        "isSystemTrayAvailable",
        staticmethod(lambda: True),
    )
    events = []

    class FakeConversation:
        def reveal(self):
            events.append("reveal")

    class FakePet:
        def __init__(self):
            self.visible = True

        def isVisible(self):
            return self.visible

        def hide(self):
            self.visible = False

        def show(self):
            self.visible = True

    class FakeApp:
        def quit(self):
            events.append("quit")

    conversation = FakeConversation()
    pet = FakePet()
    icon = menu_bar.install_menu_bar(
        conversation=conversation,
        pet=pet,
        app=FakeApp(),
    )
    try:
        assert icon is not None
        assert icon.tray.toolTip() == "FireFlyCCW"
        assert icon.pet_action.text() == "隐藏桌面角色"

        icon.open_action.trigger()
        assert events == ["reveal"]

        icon.pet_action.trigger()
        assert pet.visible is False
        assert icon.pet_action.text() == "显示桌面角色"

        icon.pet_action.trigger()
        assert pet.visible is True
        assert icon.pet_action.text() == "隐藏桌面角色"

        icon.quit_action.trigger()
        assert events[-1] == "quit"
    finally:
        icon.close()
