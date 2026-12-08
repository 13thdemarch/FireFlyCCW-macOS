"""Tier-3 local lane for checks that need a real macOS window server.

These cases are marked ``gui`` and are excluded from the CI selection
(``-m "not gui"``). Run them on a Mac with a real login session:

    uv run --locked pytest -m gui

Under ``QT_QPA_PLATFORM=offscreen`` they skip instead of failing, so a CI
runner can never mistake an offscreen window for a native one.
"""

import sys

import pytest


pytestmark = [
    pytest.mark.gui,
    pytest.mark.skipif(sys.platform != "darwin", reason="macOS-only GUI lane"),
]


def _require_cocoa():
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.platformName() != "cocoa":
        pytest.skip("requires the cocoa platform plugin (not offscreen)")


def _bubble_owner():
    from PySide6.QtWidgets import QWidget

    class _Owner(QWidget):
        always_on_top = True

        @staticmethod
        def current_theme():
            return "dark"

        @staticmethod
        def current_accent():
            return ""

    return _Owner()


def test_pet_window_is_floating_and_survives_deactivation(qapp):
    _require_cocoa()
    pytest.importorskip("AppKit")
    from AppKit import (
        NSFloatingWindowLevel,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowCollectionBehaviorStationary,
    )
    from PySide6.QtWidgets import QWidget

    from fireflyccw.desktop import _configure_darwin_window, _darwin_pet_flags, _nswindow

    widget = QWidget()
    widget.setWindowFlags(_darwin_pet_flags())
    widget.resize(200, 200)
    widget.show()
    qapp.processEvents()

    _configure_darwin_window(widget, non_activating=True)
    window = _nswindow(widget)
    assert window is not None
    assert window.level() == NSFloatingWindowLevel
    behavior = window.collectionBehavior()
    assert behavior & NSWindowCollectionBehaviorCanJoinAllSpaces
    assert behavior & NSWindowCollectionBehaviorStationary
    assert behavior & NSWindowCollectionBehaviorFullScreenAuxiliary
    assert window.hidesOnDeactivate() is False
    widget.close()


def test_bubble_reply_input_accepts_typing(qapp):
    _require_cocoa()
    from PySide6.QtTest import QTest

    from fireflyccw.desktop import FireflySpeechBubble

    bubble = FireflySpeechBubble(_bubble_owner())
    bubble.show_message("说点什么吧。")
    bubble._begin_editing()
    qapp.processEvents()

    QTest.keyClicks(bubble.reply_input, "hello")
    assert bubble.reply_input.text() == "hello"
    bubble.close()
