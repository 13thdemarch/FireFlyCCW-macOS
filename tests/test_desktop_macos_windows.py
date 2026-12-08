"""macOS window-behaviour tests for the pet and the speech bubble.

The render and flag tests run on every OS (they only need Qt and, for the
darwin branch, a simulated platform name). The window-property cases are
Cocoa-only: they need a real ``NSWindow`` and are skipped without a Cocoa
window server.
"""

import sys
import types

import pytest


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


def test_pet_darwin_flags_do_not_use_qt_tool():
    from PySide6.QtCore import Qt

    from fireflyccw.desktop import _darwin_pet_flags

    flags = _darwin_pet_flags()
    assert (flags & Qt.WindowType.WindowType_Mask) != Qt.WindowType.Tool
    assert flags & Qt.WindowType.FramelessWindowHint
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus


def test_bubble_focusability_flags(qapp, monkeypatch):
    """The darwin bubble can take focus only while editing, and never uses Tool."""
    from PySide6.QtCore import Qt

    import fireflyccw.desktop as desktop
    from fireflyccw.desktop import FireflySpeechBubble

    class _CountingBubble(FireflySpeechBubble):
        def __init__(self, owner):
            self.flags_applied = 0
            super().__init__(owner)

        def setWindowFlags(self, flags):
            self.flags_applied += 1
            super().setWindowFlags(flags)

    # Exercise the darwin branch on every OS without a Cocoa window server.
    monkeypatch.setattr(desktop, "sys", types.SimpleNamespace(platform="darwin"))
    bubble = _CountingBubble(_bubble_owner())
    applied = bubble.flags_applied
    bubble.show()

    bubble._apply_window_flags(True, accepts_focus=False)
    flags = bubble.windowFlags()
    assert (flags & Qt.WindowType.WindowType_Mask) == Qt.WindowType.Window
    assert flags & Qt.WindowType.FramelessWindowHint
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus

    # Re-applying the same flags must not recreate the native window.
    applied = bubble.flags_applied
    bubble._apply_window_flags(True, accepts_focus=False)
    assert bubble.flags_applied == applied

    bubble._apply_window_flags(True, accepts_focus=True)
    assert bubble.flags_applied == applied + 1
    applied = bubble.flags_applied
    flags = bubble.windowFlags()
    assert (flags & Qt.WindowType.WindowType_Mask) == Qt.WindowType.Window
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert not (flags & Qt.WindowType.WindowDoesNotAcceptFocus)

    bubble._apply_window_flags(True, accepts_focus=False)
    assert bubble.flags_applied > applied
    assert bubble.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus


def test_bubble_render_is_not_vacuous(qapp):
    from fireflyccw.desktop import FireflySpeechBubble

    bubble = FireflySpeechBubble(_bubble_owner())
    bubble.show_message("你好，主人。")
    bubble.resize(320, 140)
    bubble.show()
    assert bubble.width() > 200 and bubble.height() > 80
    image = bubble.grab().toImage()
    alphas = {
        image.pixelColor(x, y).alpha()
        for x in range(0, image.width(), 7)
        for y in range(0, image.height(), 7)
    }
    assert 0 in alphas and max(alphas) > 200


@pytest.mark.skipif(sys.platform != "darwin", reason="Cocoa only")
def test_configure_darwin_window_sets_floating_collection_behavior(qapp):
    pytest.importorskip("AppKit")
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.platformName() != "cocoa":
        pytest.skip("no Cocoa window server")
    from AppKit import (
        NSFloatingWindowLevel,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorStationary,
    )
    from PySide6.QtWidgets import QWidget

    from fireflyccw.desktop import _configure_darwin_window, _nswindow

    widget = QWidget()
    widget.show()
    _configure_darwin_window(widget, non_activating=True)
    window = _nswindow(widget)
    assert window is not None
    assert window.level() == NSFloatingWindowLevel
    assert window.collectionBehavior() & NSWindowCollectionBehaviorCanJoinAllSpaces
    assert window.collectionBehavior() & NSWindowCollectionBehaviorStationary
    assert window.hidesOnDeactivate() is False


@pytest.mark.skipif(sys.platform != "darwin", reason="Cocoa only")
def test_app_activation_policy_is_regular(qapp):
    pytest.importorskip("AppKit")
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.platformName() != "cocoa":
        pytest.skip("no Cocoa window server")
    from AppKit import NSApp, NSApplicationActivationPolicyRegular

    assert NSApp.activationPolicy() == NSApplicationActivationPolicyRegular


def test_pet_position_is_clamped_to_available_screen(qapp):
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QWidget

    from fireflyccw.desktop import _clamp_to_available_screen

    widget = QWidget()
    widget.move(20000, 20000)
    _clamp_to_available_screen(widget)
    visible = QGuiApplication.primaryScreen().availableGeometry()
    assert visible.intersects(widget.frameGeometry())
