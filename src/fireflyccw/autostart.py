"""Per-user login autostart integration (Windows registry and macOS LaunchAgent)."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from .i18n import tr


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "FireFlyCCW"
LAUNCH_AGENT_LABEL = "com.fireflyccw.app"


def is_autostart_supported() -> bool:
    return sys.platform in ("win32", "darwin")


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


def _installed_data_dir(environ) -> Path | None:
    """Return the Windows installed-app data root, or ``None`` on other platforms.

    Only Windows installs default to ``%APPDATA%\\FireFlyCCW``. macOS uses
    ``~/Library/Application Support/FireFlyCCW`` and has no ``APPDATA``; probing
    it there would invent a directory that never exists.
    """
    if not sys.platform.startswith("win"):
        return None
    appdata = environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "FireFlyCCW"


def _autostart_argv(
    *,
    executable: Path | None = None,
    data_dir: Path | None = None,
    environ=None,
) -> list[str]:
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
    installed_data_dir = _installed_data_dir(environ)
    if selected_data_dir is not None:
        # An explicit data directory only needs forwarding when it is not the
        # platform's installed-app default (Windows only) or the app is
        # portable/source-run. On macOS ``installed_data_dir`` is None, so an
        # explicit directory stays portable rather than probing ``APPDATA``.
        shares_installed_root = (
            installed_data_dir is not None
            and selected_data_dir.resolve() == installed_data_dir.resolve()
        )
        portable = bool(override) or (explicit and not shares_installed_root and not _source_checkout())
        if portable:
            command.extend(["--data-dir", str(selected_data_dir)])
    return command


def build_autostart_command(
    *,
    executable: Path | None = None,
    data_dir: Path | None = None,
    environ=None,
) -> str:
    return subprocess.list2cmdline(
        _autostart_argv(executable=executable, data_dir=data_dir, environ=environ)
    )


def _launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def _current_uid() -> int:
    getuid = getattr(os, "getuid", None)
    return int(getuid()) if callable(getuid) else 0


def _run_launchctl(argv: list[str], runner=None) -> bool:
    if runner is None:
        try:
            completed = subprocess.run(argv, check=False, capture_output=True)
        except OSError:
            return False
        return completed.returncode == 0
    try:
        result = runner(argv)
    except OSError:
        return False
    if result is None:
        return True
    if isinstance(result, bool):
        return result
    if isinstance(result, int):
        return result == 0
    return getattr(result, "returncode", 0) == 0


def _set_launch_agent_enabled(
    enabled: bool,
    *,
    executable: Path | None = None,
    data_dir: Path | None = None,
    environ=None,
    runner=None,
    uid: int | None = None,
) -> tuple[bool, str]:
    path = _launch_agent_path()
    domain = f"gui/{_current_uid() if uid is None else uid}"
    if not enabled:
        try:
            if path.is_file():
                _run_launchctl(["launchctl", "bootout", domain, str(path)], runner)
                path.unlink()
        except OSError:
            return False, tr("开机自启设置保存失败，请检查当前用户的 LaunchAgents 权限。")
        return True, tr("已关闭开机自动启动。")
    try:
        command = _autostart_argv(
            executable=executable,
            data_dir=data_dir,
            environ=environ,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        was_installed = path.is_file()
        with path.open("wb") as handle:
            plistlib.dump(
                {
                    "Label": LAUNCH_AGENT_LABEL,
                    "ProgramArguments": command,
                    "RunAtLoad": True,
                },
                handle,
                sort_keys=True,
            )
    except (OSError, ValueError):
        return False, tr("开机自启设置保存失败，请检查当前用户的 LaunchAgents 权限。")
    if was_installed:
        _run_launchctl(["launchctl", "bootout", domain, str(path)], runner)
    if not _run_launchctl(["launchctl", "bootstrap", domain, str(path)], runner):
        try:
            path.unlink()
        except OSError:
            pass
        return False, tr("开机自启设置保存失败，请检查当前用户的 LaunchAgents 权限。")
    return True, tr("已开启开机自动启动。")


def get_autostart_enabled(*, registry=None) -> bool:
    if sys.platform == "darwin":
        return _launch_agent_path().is_file()
    if sys.platform != "win32":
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
    runner=None,
    uid: int | None = None,
) -> tuple[bool, str]:
    if sys.platform == "darwin":
        return _set_launch_agent_enabled(
            enabled,
            executable=executable,
            data_dir=data_dir,
            environ=environ,
            runner=runner,
            uid=uid,
        )
    if sys.platform != "win32":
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
