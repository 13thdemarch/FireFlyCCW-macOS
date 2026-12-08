import sys
from pathlib import Path

import pytest

from fireflyccw import platform_support as ps


def test_shell_spec_uses_posix_shell_on_darwin(monkeypatch):
    monkeypatch.setattr(ps, "IS_WINDOWS", False)
    spec = ps.shell_spec("echo hi")
    assert spec.argv == ["/bin/sh", "-c", "echo hi"]
    assert spec.start_new_session is True
    assert spec.creationflags == 0


def test_shell_spec_keeps_powershell_prelude_on_windows(monkeypatch):
    monkeypatch.setattr(ps, "IS_WINDOWS", True)
    spec = ps.shell_spec("echo hi")
    assert spec.argv[0].lower().startswith("powershell")
    assert spec.argv[-1].endswith("echo hi")
    assert "[Console]::OutputEncoding" in spec.argv[-1]
    assert spec.start_new_session is False
    assert spec.creationflags != 0


def test_shell_flavor_note_names_the_actual_shell(monkeypatch):
    monkeypatch.setattr(ps, "IS_WINDOWS", False)
    assert "PowerShell" not in ps.shell_flavor_note()
    monkeypatch.setattr(ps, "IS_WINDOWS", True)
    assert "PowerShell" in ps.shell_flavor_note()


@pytest.mark.parametrize(
    "flag, expected_prefix",
    [("IS_MACOS", ["open", "-R"]), ("IS_WINDOWS", ["explorer.exe", "/select,"])],
)
def test_reveal_in_file_manager_uses_native_selection(monkeypatch, flag, expected_prefix):
    monkeypatch.setattr(ps, "IS_MACOS", flag == "IS_MACOS")
    monkeypatch.setattr(ps, "IS_WINDOWS", flag == "IS_WINDOWS")
    monkeypatch.setattr(ps.shutil, "which", lambda name: f"/usr/bin/{name}")
    calls = []
    monkeypatch.setattr(ps.subprocess, "Popen", lambda argv, **kw: calls.append(argv) or object())
    assert ps.reveal_in_file_manager(Path("/tmp/a b.txt")) is True
    assert calls[0][:2] == expected_prefix and calls[0][-1].endswith("a b.txt")


def test_reveal_in_file_manager_returns_none_when_the_helper_is_missing(monkeypatch):
    monkeypatch.setattr(ps, "IS_MACOS", True)
    monkeypatch.setattr(ps, "IS_WINDOWS", False)
    monkeypatch.setattr(ps.shutil, "which", lambda name: None)
    assert ps.reveal_in_file_manager(Path("/tmp/x.txt")) is None


def test_reveal_in_file_manager_returns_false_when_the_launch_fails(monkeypatch):
    monkeypatch.setattr(ps, "IS_MACOS", True)
    monkeypatch.setattr(ps, "IS_WINDOWS", False)
    monkeypatch.setattr(ps.shutil, "which", lambda name: "/usr/bin/open")

    def boom(*_a, **_k):
        raise OSError("open")

    monkeypatch.setattr(ps.subprocess, "Popen", boom)
    assert ps.reveal_in_file_manager(Path("/tmp/x.txt")) is False


def test_app_icon_path_prefers_icns_on_macos(monkeypatch, tmp_path):
    (tmp_path / "firefly_avatar.icns").write_bytes(b"icns")
    (tmp_path / "firefly_avatar.png").write_bytes(b"png")
    monkeypatch.setattr(ps, "ASSETS_DIR", tmp_path)
    monkeypatch.setattr(ps, "IS_MACOS", True)
    assert ps.app_icon_path().name == "firefly_avatar.icns"


def test_app_icon_path_falls_back_to_png_without_icns(monkeypatch, tmp_path):
    (tmp_path / "firefly_avatar.png").write_bytes(b"png")
    monkeypatch.setattr(ps, "ASSETS_DIR", tmp_path)
    monkeypatch.setattr(ps, "IS_MACOS", True)
    assert ps.app_icon_path().name == "firefly_avatar.png"
