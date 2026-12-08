import gc
import os
import sys

# Hosted CI has no display; use Qt's offscreen platform there. Locally leave the
# native plugin alone so tier-3 manual runs still create real windows.
if os.environ.get("CI"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QThread, QThreadPool, Qt
from PySide6.QtWidgets import QApplication


def _configure_qt():
    if QApplication.instance() is None:
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)


def _main_thread_app():
    app = QApplication.instance()
    if app is None:
        return None
    try:
        return app if QThread.currentThread() == app.thread() else None
    except RuntimeError:
        return None


def _flush_qt(app):
    try:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    except RuntimeError:
        pass
    try:
        app.processEvents()
    except RuntimeError:
        pass
    gc.collect()
    try:
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    except RuntimeError:
        pass
    try:
        app.processEvents()
    except RuntimeError:
        pass


_configure_qt()


@pytest.fixture(scope="session")
def qapp():
    """Return the process-wide QApplication, creating it on first use."""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture(autouse=True)
def _never_request_real_screen_recording(monkeypatch):
    """Keep unittest suites from opening a real TCC dialog.

    The companion's permission seam is the only thing that may call
    ``CGRequestScreenCaptureAccess``; tests that exercise the denied path
    monkeypatch these functions explicitly.
    """
    if sys.platform != "darwin":
        return
    from fireflyccw import macos_desktop

    monkeypatch.setattr(macos_desktop, "has_screen_recording_permission", lambda: True)

    def _forbidden():
        raise AssertionError("tests must not request real Screen Recording permission")

    monkeypatch.setattr(
        macos_desktop, "request_screen_recording_permission", _forbidden
    )



def pytest_configure(config):
    _configure_qt()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    yield
    app = _main_thread_app()
    if app is not None:
        _flush_qt(app)


def pytest_sessionfinish(session, exitstatus):
    app = _main_thread_app()
    if app is None:
        return

    for widget in list(app.topLevelWidgets()):
        try:
            shutdown = getattr(widget, "shutdown", None)
            if callable(shutdown):
                shutdown()
            widget.hide()
            widget.close()
            widget.deleteLater()
        except RuntimeError:
            pass

    exporter = sys.modules.get("fireflyccw.writing.exporter")
    dispatcher = getattr(exporter, "_PDF_DISPATCHER", None) if exporter else None
    if dispatcher is not None:
        try:
            from shiboken6 import isValid

            if isValid(dispatcher):
                dispatcher.deleteLater()
        except (RuntimeError, TypeError):
            pass
        exporter._PDF_DISPATCHER = None

    QThreadPool.globalInstance().waitForDone(3000)
    _flush_qt(app)
