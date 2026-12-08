"""Per-user Windows startup integration."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from .i18n import tr


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "FireFlyCCW"


def is_autostart_supported() -> bool:
    return sys.platform == "win32"


def _registry(registry=None):
    if registry is not None:
        return registry
    if not is_autostart_supported():
        return None
    import winreg

    return winreg


def _source_checkout() -> bool:
    root = Path(__file__).resolve().parents[2]
    return (root / "pyproject.toml").is_file() and (root / ".git").exists()


def build_autostart_command(
    *,
    executable: Path | None = None,
    data_dir: Path | None = None,
    environ=None,
) -> str:
    environ = os.environ if environ is None else environ
    executable = Path(executable or sys.executable)
    pythonw = executable.with_name("pythonw.exe")
    executable = pythonw if pythonw.is_file() else executable
    command = [str(executable), "-m", "fireflyccw.cli", "desktop"]
    override = environ.get("FIREFLY_DATA_DIR", "").strip()
    if any(char in str(executable) + str(data_dir or "") + override for char in ("\r", "\n", "\x00")):
        raise ValueError(tr("自启动命令无效。"))
    explicit = data_dir is not None
    selected_data_dir = Path(data_dir or override).expanduser().resolve() if (data_dir or override) else None
    installed_data_dir = Path(
        environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
    ) / "FireFlyCCW"
    if selected_data_dir is not None:
        portable = bool(override) or (
            explicit
            and selected_data_dir.resolve() != installed_data_dir.resolve()
            and not _source_checkout()
        )
        if portable:
            command.extend(["--data-dir", str(selected_data_dir)])
    return subprocess.list2cmdline(command)


def get_autostart_enabled(*, registry=None) -> bool:
    if not is_autostart_supported():
        return False
    registry = _registry(registry)
    try:
        with registry.OpenKey(registry.HKEY_CURRENT_USER, RUN_KEY, 0, registry.KEY_READ) as key:
            value, _ = registry.QueryValueEx(key, RUN_VALUE)
            return bool(str(value).strip())
    except (OSError, AttributeError):
        return False


def set_autostart_enabled(
    enabled: bool,
    *,
    registry=None,
    executable: Path | None = None,
    data_dir: Path | None = None,
    environ=None,
) -> tuple[bool, str]:
    if not is_autostart_supported():
        return False, tr("当前系统暂不支持开机自启。")
    registry = _registry(registry)
    try:
        if enabled:
            with registry.CreateKeyEx(
                registry.HKEY_CURRENT_USER,
                RUN_KEY,
                0,
                registry.KEY_SET_VALUE,
            ) as key:
                registry.SetValueEx(
                    key,
                    RUN_VALUE,
                    0,
                    registry.REG_SZ,
                    build_autostart_command(
                        executable=executable,
                        data_dir=data_dir,
                        environ=environ,
                    ),
                )
            return True, tr("已开启开机自动启动。")
        try:
            with registry.OpenKey(
                registry.HKEY_CURRENT_USER,
                RUN_KEY,
                0,
                registry.KEY_SET_VALUE,
            ) as key:
                registry.DeleteValue(key, RUN_VALUE)
        except FileNotFoundError:
            pass
        return True, tr("已关闭开机自动启动。")
    except OSError:
        return False, tr("开机自启设置保存失败，请检查当前 Windows 用户权限。")
