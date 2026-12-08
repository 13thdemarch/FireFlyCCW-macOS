"""Tests for the macOS Screen Recording permission gate in the screen companion."""

import sys

import pytest
from PySide6.QtGui import QPixmap

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="TCC only on macOS")

from fireflyccw import screen_companion as sc


def _controller(monkeypatch, *, allowed: bool):
    """Build a controller whose permission seam never reaches the real TCC API."""
    requests = []
    notifications = []
    opened = []
    monkeypatch.setattr(sc.macos_desktop, "is_available", lambda: True)
    monkeypatch.setattr(sc.macos_desktop, "has_screen_recording_permission", lambda: allowed)
    monkeypatch.setattr(
        sc.macos_desktop,
        "request_screen_recording_permission",
        lambda: requests.append(True) or allowed,
    )
    monkeypatch.setattr(
        sc.macos_desktop, "notify", lambda title, message: notifications.append((title, message))
    )
    monkeypatch.setattr(
        sc.macos_desktop, "open_screen_recording_settings", lambda: opened.append(True)
    )
    sent = []
    ctl = sc.ScreenCompanionController(
        foreground_provider=lambda: sc.ForegroundInfo(),
        screen_provider=lambda: object(),
    )
    ctl.notice.connect(sent.append)
    return ctl, sent, requests, notifications, opened


def test_trigger_now_without_permission_emits_notice(monkeypatch):
    ctl, sent, requests, notifications, opened = _controller(monkeypatch, allowed=False)
    assert ctl.trigger_now() is False
    assert sent and "屏幕录制" in sent[0]
    assert requests == [True], "the gate must ask through the injected seam exactly once"
    assert opened == [True], "the System Settings pane must be opened once"
    assert notifications and notifications[0][0] == "FireFlyCCW"
    assert "屏幕录制" in notifications[0][1]
    assert "系统设置" in sent[0] and "重启" in sent[0]


def test_permission_notice_is_sent_once_per_controller(monkeypatch):
    ctl, sent, requests, notifications, opened = _controller(monkeypatch, allowed=False)
    ctl.trigger_now()
    ctl.trigger_now()
    assert len(sent) == 1
    assert len(notifications) == 1
    assert len(opened) == 1
    assert len(requests) == 1


def test_granted_permission_reaches_the_screen_provider(monkeypatch, qapp):
    calls = []

    class _NullScreen:
        def grabWindow(self, _wid):
            return QPixmap()

    monkeypatch.setattr(sc.macos_desktop, "is_available", lambda: True)
    monkeypatch.setattr(sc.macos_desktop, "has_screen_recording_permission", lambda: True)

    def _forbidden():
        raise AssertionError("an already-granted permission must not be requested")

    monkeypatch.setattr(
        sc.macos_desktop, "request_screen_recording_permission", _forbidden
    )
    sent = []
    ctl = sc.ScreenCompanionController(
        foreground_provider=lambda: sc.ForegroundInfo(),
        screen_provider=lambda: calls.append(True) or _NullScreen(),
    )
    ctl.notice.connect(sent.append)
    assert ctl.trigger_now() is False  # the null capture still stops the run
    assert calls, "granted permission must proceed past the gate to the screen provider"
    assert sent and "暂时无法获取" in sent[0]
    assert all("屏幕录制" not in message for message in sent)


def test_denied_permission_never_reaches_the_screen_provider(monkeypatch):
    calls = []
    monkeypatch.setattr(sc.macos_desktop, "is_available", lambda: True)
    monkeypatch.setattr(sc.macos_desktop, "has_screen_recording_permission", lambda: False)
    monkeypatch.setattr(sc.macos_desktop, "request_screen_recording_permission", lambda: False)
    monkeypatch.setattr(sc.macos_desktop, "notify", lambda *_args: None)
    monkeypatch.setattr(sc.macos_desktop, "open_screen_recording_settings", lambda: None)
    ctl = sc.ScreenCompanionController(
        foreground_provider=lambda: sc.ForegroundInfo(),
        screen_provider=lambda: calls.append(True) or object(),
    )
    assert ctl._run_check(manual=True) is False
    assert calls == []
