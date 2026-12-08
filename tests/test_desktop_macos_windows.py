"""macOS window-behaviour tests for the pet and the speech bubble.

The render case runs on every OS (it only needs Qt's raster paint engine).
The window-property cases are Cocoa-only: they need a real ``NSWindow`` and are
skipped when PyObjC is not installed.
"""

import sys

import pytest


def test_pet_darwin_flags_do_not_use_qt_tool():
    from PySide6.QtCore import Qt

    from fireflyccw.desktop import _darwin_pet_flags

    flags = _darwin_pet_flags()
    assert not (flags & Qt.WindowType.Tool)
    assert flags & Qt.WindowType.FramelessWindowHint
    assert flags & Qt.WindowType.WindowStaysOnTopHint
    assert flags & Qt.WindowType.WindowDoesNotAcceptFocus


def test_bubble_render_is_not_vacuous(qapp):
    from PySide6.QtWidgets import QWidget

    from fireflyccw.desktop import FireflySpeechBubble

    class _Owner(QWidget):
        always_on_top = True

        @staticmethod
        def current_theme():
            return "dark"

        @staticmethod
        def current_accent():
            return ""

    owner = _Owner()
    bubble = FireflySpeechBubble(owner)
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


@pytest.mark.skipif(sys.platform != "darwin", reason="Cocoa only")
def test_pet_position_is_clamped_to_available_screen(qapp):
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QWidget

    from fireflyccw.desktop import _clamp_to_available_screen

    widget = QWidget()
    widget.move(20000, 20000)
    _clamp_to_available_screen(widget)
    visible = QGuiApplication.primaryScreen().availableGeometry()
    assert visible.intersects(widget.frameGeometry())
