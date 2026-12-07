"""Tests for WebEngine memory bounds, hidden-window freeze, and screenshot release."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWidgets import QApplication, QWidget

from fireflyccw.conversation.window import ConversationWindow
from fireflyccw.desktop import (
    FireflySpeechBubble,
    _configure_webengine_memory,
    _configure_webengine_profile,
)
from fireflyccw.screen_companion import DesktopInteractionSession
from fireflyccw.smoke import OfflineModel


def _app():
    if QApplication.instance() is None:
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    return QApplication.instance() or QApplication([])


def test_webengine_memory_flags_and_profile_bounds():
    _app()
    with patch.dict(os.environ, {"QTWEBENGINE_CHROMIUM_FLAGS": "--custom-flag"}, clear=False):
        merged = _configure_webengine_memory()
        assert "--custom-flag" in merged
        assert "--js-flags=--max-old-space-size=192" in merged
        assert "--disable-extensions" in merged
        # Idempotent when called twice.
        merged_again = _configure_webengine_memory()
        assert merged_again.count("--disable-extensions") == 1

    _configure_webengine_profile()
    profile = QWebEngineProfile.defaultProfile()
    assert profile.httpCacheType() == QWebEngineProfile.HttpCacheType.MemoryHttpCache
    assert profile.httpCacheMaximumSize() == 8 * 1024 * 1024
    assert profile.persistentCookiesPolicy() == QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
    assert profile.isSpellCheckEnabled() is False


def test_bubble_hide_releases_cached_screenshot_when_idle():
    app = _app()

    class _Owner(QWidget):
        always_on_top = True
        screen_companion = SimpleNamespace(
            bubble_engaged=False,
            session=DesktopInteractionSession(jpeg_bytes=b"fake-jpeg-bytes"),
        )

        def current_theme(self):
            return "dark"

        def current_accent(self):
            return "#5ce5c2"

    owner = _Owner()
    bubble = FireflySpeechBubble(owner)
    try:
        bubble.show_message("测试消息", interactive=True)
        app.processEvents()
        assert owner.screen_companion.session.jpeg_bytes == b"fake-jpeg-bytes"
        bubble.hide()
        app.processEvents()
        assert owner.screen_companion.session.jpeg_bytes == b""
    finally:
        bubble.close()
        owner.close()


def test_conversation_window_freezes_when_hidden_and_wakes_on_show(tmp_path):
    app = _app()
    window = ConversationWindow(
        root=Path(tmp_path) / "data",
        model_factory=lambda _mode: OfflineModel(),
        settings_path=Path(tmp_path) / ".env",
        settings_environ={},
    )
    try:
        window.show()
        app.processEvents()
        # Visible window must not freeze.
        window._freeze_if_hidden()
        assert window.view.page().lifecycleState() == QWebEnginePage.LifecycleState.Active

        # Hidden window with active request must not freeze.
        window.hide()
        app.processEvents()
        window.bridge.busy_id = "conv-1"
        window._freeze_if_hidden()
        assert window.view.page().lifecycleState() == QWebEnginePage.LifecycleState.Active

        # Hidden idle window freezes cleanly and wakes immediately on reveal.
        window.bridge.busy_id = None
        window._freeze_if_hidden()
        assert window.view.page().lifecycleState() == QWebEnginePage.LifecycleState.Frozen

        window.reveal()
        app.processEvents()
        assert window.view.page().lifecycleState() == QWebEnginePage.LifecycleState.Active
    finally:
        window.shutdown()
        window.close()
