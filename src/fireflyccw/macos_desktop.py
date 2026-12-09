"""Thin, Qt-free Cocoa/Quartz primitives for the macOS desktop.

The module itself is importable on every platform: ``AppKit`` and ``Quartz``
are imported lazily inside the functions that need them, so a Windows or Linux
process never loads PyObjC. Call :func:`is_available` before relying on the
primitives; every other function raises or returns its documented empty value
when PyObjC is missing.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from typing import Any

SCREEN_RECORDING_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
)

_COCOA: tuple[Any, Any] | None = None


def _cocoa() -> tuple[Any, Any]:
    """Import and cache ``(AppKit, Quartz)`` on first use."""
    global _COCOA
    if _COCOA is None:
        import AppKit
        import Quartz

        _COCOA = (AppKit, Quartz)
    return _COCOA


def _appkit() -> Any:
    return _cocoa()[0]


def _quartz() -> Any:
    return _cocoa()[1]


def is_available() -> bool:
    """Return whether the Cocoa primitives can run on this process.

    Honest by construction: True only on macOS with the PyObjC frameworks
    importable. It never imports Cocoa on other platforms and never raises.
    """
    if sys.platform != "darwin":
        return False
    try:
        _cocoa()
    except Exception:
        return False
    return True


def frontmost_application() -> tuple[str, str, int]:
    """Return ``(localized name, bundle identifier, pid)`` of the frontmost app."""
    app = _appkit().NSWorkspace.sharedWorkspace().frontmostApplication()
    if app is None:
        raise RuntimeError("no frontmost application is available")
    name = str(app.localizedName() or "")
    bundle_id = str(app.bundleIdentifier() or "")
    return name, bundle_id, int(app.processIdentifier())


def _window_infos(pid: int) -> list[dict]:
    """Return on-screen, layer-0 window dictionaries for ``pid``, front to back."""
    quartz = _quartz()
    raw = quartz.CGWindowListCopyWindowInfo(
        quartz.kCGWindowListOptionOnScreenOnly, quartz.kCGNullWindowID
    )
    if not raw:
        return []
    windows: list[dict] = []
    for info in raw:
        try:
            if int(info.get(quartz.kCGWindowOwnerPID, -1)) != int(pid):
                continue
            if int(info.get(quartz.kCGWindowLayer, -1)) != 0:
                continue
        except (TypeError, ValueError):
            continue
        windows.append(info)
    return windows


def on_screen_window_title(pid: int) -> str:
    """Return the frontmost standard window title for ``pid``.

    ``kCGWindowName`` is only readable with Screen Recording consent, so an
    empty string is the normal pre-consent answer.
    """
    quartz = _quartz()
    windows = _window_infos(pid)
    if not windows:
        return ""
    return str(windows[0].get(quartz.kCGWindowName) or "").strip()


def window_bounds(pid: int) -> tuple[float, float, float, float] | None:
    """Return ``(x, y, width, height)`` of the frontmost window, or None."""
    quartz = _quartz()
    windows = _window_infos(pid)
    if not windows:
        return None
    bounds = windows[0].get(quartz.kCGWindowBounds)
    if bounds is None:
        return None
    try:
        return (
            float(bounds["X"]),
            float(bounds["Y"]),
            float(bounds["Width"]),
            float(bounds["Height"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def screen_bounds() -> tuple[float, float, float, float]:
    """Return ``(x, y, width, height)`` of the main screen's frame."""
    screen = _appkit().NSScreen.mainScreen()
    if screen is None:
        raise RuntimeError("no main screen is available")
    frame = screen.frame()
    return (
        float(frame.origin.x),
        float(frame.origin.y),
        float(frame.size.width),
        float(frame.size.height),
    )


def is_fullscreen_window(pid: int) -> bool:
    """Return whether the frontmost window covers the main screen within 2 px."""
    bounds = window_bounds(pid)
    if bounds is None:
        return False
    _, _, screen_width, screen_height = screen_bounds()
    return abs(bounds[2] - screen_width) <= 2 and abs(bounds[3] - screen_height) <= 2


def idle_seconds() -> float:
    """Return seconds since the last user input event in the session."""
    quartz = _quartz()
    value = float(
        quartz.CGEventSourceSecondsSinceLastEventType(
            quartz.kCGEventSourceStateCombinedSessionState,
            quartz.kCGAnyInputEventType,
        )
    )
    if not math.isfinite(value) or value < 0.0:
        return 0.0
    return value


def has_screen_recording_permission() -> bool:
    """Return whether this process may read other applications' window content."""
    return bool(_quartz().CGPreflightScreenCaptureAccess())


def request_screen_recording_permission() -> bool:
    """Ask macOS once for Screen Recording access and return the new state."""
    return bool(_quartz().CGRequestScreenCaptureAccess())


def capture_main_display_png() -> bytes | None:
    """Capture the on-screen desktop as PNG bytes, or None when unavailable."""
    quartz = _quartz()
    image = None
    try:
        factory = getattr(quartz, "CGWindowListCreateImage", None)
        if factory is not None:
            image = factory(
                quartz.CGRectInfinite,
                quartz.kCGWindowListOptionOnScreenOnly,
                quartz.kCGNullWindowID,
                quartz.kCGWindowImageDefault,
            )
        if image is None:
            display_factory = getattr(quartz, "CGDisplayCreateImage", None)
            if display_factory is not None:
                image = display_factory(quartz.CGMainDisplayID())
        if image is None:
            return None

        data = quartz.CFDataCreateMutable(None, 0)
        destination = quartz.CGImageDestinationCreateWithData(data, "public.png", 1, None)
        if destination is None:
            return None
        quartz.CGImageDestinationAddImage(destination, image, None)
        if not quartz.CGImageDestinationFinalize(destination):
            return None
        return bytes(data)
    except Exception:
        return None


def _applescript_literal(text: str) -> str:
    """Quote ``text`` as a single-line AppleScript string literal."""
    cleaned = str(text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", " ")
    return json.dumps(cleaned, ensure_ascii=False)


def notify(title: str, message: str) -> None:
    """Show a native notification; never raises and never blocks the caller."""
    if sys.platform != "darwin":
        return
    script = (
        f"display notification {_applescript_literal(message)} "
        f"with title {_applescript_literal(title)}"
    )
    try:
        subprocess.run(
            ["osascript", "-e", script],
            check=False,
            capture_output=True,
            timeout=10,
        )
    except Exception:
        return


def open_screen_recording_settings() -> None:
    """Open the Screen Recording pane of System Settings."""
    if sys.platform != "darwin":
        return
    try:
        subprocess.run(
            ["open", SCREEN_RECORDING_SETTINGS_URL],
            check=False,
            capture_output=True,
            timeout=10,
        )
    except Exception:
        return
