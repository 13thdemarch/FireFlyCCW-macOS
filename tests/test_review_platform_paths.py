"""Platform-specific review paths: OfficeCLI lookup and file-manager reveal."""

import json
import subprocess
from pathlib import Path

import pytest

from PySide6.QtCore import QUrl

from fireflyccw import platform_support
from fireflyccw.review import bridge as review_bridge
from fireflyccw.review import documents
from fireflyccw.review.bridge import ReviewBridge


def _fake_run(calls):
    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout='{"success": true}', stderr="")

    return run


def test_documents_finds_officecli_on_path_off_windows(monkeypatch, tmp_path):
    executable = tmp_path / "bin" / "officecli"
    executable.parent.mkdir()
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(platform_support, "IS_WINDOWS", False)
    monkeypatch.setattr(platform_support, "IS_MACOS", True)
    monkeypatch.setattr(documents.shutil, "which", lambda name: str(executable))
    monkeypatch.setattr(
        Path, "home", classmethod(lambda cls: pytest.fail("AppData probed off Windows"))
    )
    calls = []
    monkeypatch.setattr(documents.subprocess, "run", _fake_run(calls))

    assert documents.office("paragraphs") == {"success": True}
    assert calls[0][0] == str(executable)

    # Without a PATH hit, macOS must not fall back to the Windows AppData install.
    monkeypatch.setattr(platform_support, "IS_MACOS", False)
    monkeypatch.setattr(documents.shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="OfficeCLI"):
        documents.office("paragraphs")


def test_documents_probes_macos_homebrew_paths(monkeypatch, tmp_path):
    homebrew = tmp_path / "opt/homebrew/bin"
    homebrew.mkdir(parents=True)
    candidate = homebrew / "officecli"
    candidate.write_text("#!/bin/sh\n", encoding="utf-8")
    intel = tmp_path / "usr/local/bin/officecli"

    monkeypatch.setattr(platform_support, "IS_WINDOWS", False)
    monkeypatch.setattr(platform_support, "IS_MACOS", True)
    monkeypatch.setattr(documents.shutil, "which", lambda name: None)
    monkeypatch.setattr(documents, "MACOS_OFFICECLI_CANDIDATES", (intel, candidate))
    monkeypatch.setattr(
        Path, "home", classmethod(lambda cls: pytest.fail("AppData probed on macOS"))
    )
    calls = []
    monkeypatch.setattr(documents.subprocess, "run", _fake_run(calls))

    assert documents.office("paragraphs") == {"success": True}
    assert calls[0][0] == str(candidate)


def test_documents_probes_appdata_on_windows(monkeypatch, tmp_path):
    home = tmp_path / "Users" / "tester"
    candidate = home / "AppData" / "Local" / "OfficeCLI" / "officecli.exe"
    candidate.parent.mkdir(parents=True)
    candidate.write_bytes(b"")
    monkeypatch.setattr(platform_support, "IS_WINDOWS", True)
    monkeypatch.setattr(documents.shutil, "which", lambda name: None)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    calls = []
    monkeypatch.setattr(documents.subprocess, "run", _fake_run(calls))

    assert documents.office("paragraphs") == {"success": True}
    assert calls[0][0] == str(candidate)


def test_bridge_reveal_uses_platform_helper(monkeypatch, tmp_path):
    target = tmp_path / "导出.docx"
    target.write_text("x", encoding="utf-8")
    bridge = ReviewBridge(None, None)
    revealed = []
    try:
        monkeypatch.setattr(bridge, "_export_path", lambda host_path: target)
        monkeypatch.setattr(
            platform_support,
            "reveal_in_file_manager",
            lambda path: revealed.append(path) or True,
        )
        payload = json.loads(bridge.revealExportFile(str(target)))
    finally:
        bridge.timer.stop()

    assert payload == {"ok": True}
    assert revealed == [target]


def test_bridge_reveal_falls_back_to_enclosing_folder(monkeypatch, tmp_path):
    target = tmp_path / "导出.docx"
    target.write_text("x", encoding="utf-8")
    bridge = ReviewBridge(None, None)
    opened = []
    try:
        monkeypatch.setattr(bridge, "_export_path", lambda host_path: target)
        monkeypatch.setattr(platform_support, "reveal_in_file_manager", lambda path: None)
        monkeypatch.setattr(
            review_bridge.QDesktopServices,
            "openUrl",
            lambda url: opened.append(url) or True,
        )
        payload = json.loads(bridge.revealExportFile(str(target)))
    finally:
        bridge.timer.stop()

    assert payload == {"ok": True}
    assert opened == [QUrl.fromLocalFile(str(target.parent))]


def test_bridge_reveal_reports_error_when_fallback_fails(monkeypatch, tmp_path):
    target = tmp_path / "导出.docx"
    target.write_text("x", encoding="utf-8")
    bridge = ReviewBridge(None, None)
    try:
        monkeypatch.setattr(bridge, "_export_path", lambda host_path: target)
        monkeypatch.setattr(platform_support, "reveal_in_file_manager", lambda path: False)
        monkeypatch.setattr(review_bridge.QDesktopServices, "openUrl", lambda url: False)
        payload = json.loads(bridge.revealExportFile(str(target)))
    finally:
        bridge.timer.stop()

    assert payload == {"ok": False, "error": "系统未能打开导出目录。"}
