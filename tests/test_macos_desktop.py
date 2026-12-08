import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="Cocoa only")
AppKit = pytest.importorskip("AppKit")

from fireflyccw import macos_desktop as md


def test_frontmost_application_reports_the_current_process():
    name, bundle, pid = md.frontmost_application()
    assert isinstance(name, str) and bundle is not None
    assert pid > 0


def test_idle_seconds_is_non_negative_and_finite():
    assert 0.0 <= md.idle_seconds() < 10**9


def test_screen_bounds_are_positive():
    w, h = md.screen_bounds()[2], md.screen_bounds()[3]
    assert w >= 800 and h >= 600


def test_fullscreen_detection_is_consistent_with_screen_bounds():
    pid = md.frontmost_application()[2]
    bounds = md.window_bounds(pid)
    if bounds is None:
        pytest.skip("frontmost app has no standard window layer")
    assert md.is_fullscreen_window(pid) == (abs(bounds[2] - md.screen_bounds()[2]) <= 2
                                            and abs(bounds[3] - md.screen_bounds()[3]) <= 2)


def test_notify_does_not_raise(monkeypatch):
    calls = []
    monkeypatch.setattr(md.subprocess, "run", lambda argv, **kw: calls.append(argv))
    md.notify("FireFlyCCW", "需要屏幕录制权限")
    assert calls and calls[0][0] in {"osascript", "/usr/bin/osascript"}


def test_notify_escapes_applescript_quotes(monkeypatch):
    calls = []
    monkeypatch.setattr(md.subprocess, "run", lambda argv, **kw: calls.append(argv))
    md.notify('Title "quoted"', 'He said "hi" \\ bye')
    script = " ".join(calls[0])
    assert '\\"quoted\\"' in script
    assert '\\"hi\\"' in script
    assert "\\\\" in script


def test_is_available_reports_true_when_cocoa_imports():
    assert md.is_available() is True
