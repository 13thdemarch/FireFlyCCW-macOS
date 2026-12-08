from __future__ import annotations

import json
import sys
from pathlib import Path

from fireflyccw import autostart
from fireflyccw.preferences import PreferencesBridge


class FakeKey:
    def __init__(self, values):
        self.values = values

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class FakeRegistry:
    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def OpenKey(self, *_args):
        if not self.values:
            raise OSError
        return FakeKey(self.values)

    def CreateKeyEx(self, *_args):
        return FakeKey(self.values)

    def QueryValueEx(self, _key, name):
        if name not in self.values:
            raise OSError
        return self.values[name], self.REG_SZ

    def SetValueEx(self, _key, name, _reserved, _kind, value):
        self.values[name] = value

    def DeleteValue(self, _key, name):
        if name not in self.values:
            raise OSError
        del self.values[name]


def test_build_autostart_command_installed_and_portable(tmp_path, monkeypatch):
    executable_dir = tmp_path / "python"
    executable_dir.mkdir()
    executable = executable_dir / "python.exe"
    executable.touch()
    (executable_dir / "pythonw.exe").touch()
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    installed = autostart.build_autostart_command(
        executable=executable,
        environ={"APPDATA": str(tmp_path / "appdata")},
    )
    assert "pythonw.exe" in installed
    assert "-m fireflyccw.cli desktop" in installed
    monkeypatch.setattr(autostart, "_source_checkout", lambda: False)
    portable = autostart.build_autostart_command(
        executable=executable,
        data_dir=tmp_path / "portable folder",
        environ={"APPDATA": str(tmp_path / "appdata")},
    )
    assert "--data-dir" in portable
    assert "portable folder" in portable
    monkeypatch.setattr(autostart, "_source_checkout", lambda: True)
    source = autostart.build_autostart_command(
        executable=executable,
        data_dir=tmp_path / "source",
        environ={"APPDATA": str(tmp_path / "appdata")},
    )
    assert "--data-dir" not in source


def test_registry_read_write_delete(monkeypatch):
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    registry = FakeRegistry()
    assert not autostart.get_autostart_enabled(registry=registry)
    ok, message = autostart.set_autostart_enabled(
        True,
        registry=registry,
        executable=Path(sys.executable),
        environ={"APPDATA": str(Path.home() / "AppData" / "Roaming")},
    )
    assert ok and "开启" in message
    assert autostart.get_autostart_enabled(registry=registry)
    ok, message = autostart.set_autostart_enabled(False, registry=registry)
    assert ok and "关闭" in message
    assert not autostart.get_autostart_enabled(registry=registry)


def test_non_windows_fallback(monkeypatch):
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    assert not autostart.is_autostart_supported()
    assert not autostart.get_autostart_enabled()
    assert autostart.set_autostart_enabled(True) == (False, "当前系统暂不支持开机自启。")


def test_preferences_bridge_set_launch_at_startup(tmp_path, monkeypatch):
    monkeypatch.setattr(autostart.sys, "platform", "linux")
    bridge = PreferencesBridge(None, root=tmp_path)
    result = json.loads(bridge.setLaunchAtStartup(True))
    assert not result["ok"]
    assert "不支持" in result["message"]


def test_autostart_normalizes_data_dir_and_falls_back_to_python(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart.sys, "platform", "win32")
    executable = tmp_path / "python.exe"
    executable.touch()
    command = autostart.build_autostart_command(
        executable=executable,
        environ={"FIREFLY_DATA_DIR": "  relative-data  ", "APPDATA": str(tmp_path)},
    )
    assert str((Path.cwd() / "relative-data").resolve()) in command
    assert "python.exe" in command


def test_autostart_delete_permission_error_is_reported(monkeypatch):
    monkeypatch.setattr(autostart.sys, "platform", "win32")

    class PermissionRegistry(FakeRegistry):
        def DeleteValue(self, _key, _name):
            raise PermissionError

    ok, _ = autostart.set_autostart_enabled(False, registry=PermissionRegistry())
    assert not ok
