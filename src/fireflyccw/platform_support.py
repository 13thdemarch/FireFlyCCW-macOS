"""Platform-specific values shared by the desktop app.

Everything that differs between Windows, macOS and Linux is expressed here so
that the rest of the package does not need to inspect ``os.name`` itself.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = sys.platform.startswith("win")
IS_MACOS = sys.platform == "darwin"
IS_POSIX = os.name != "nt"

ASSETS_DIR = Path(__file__).resolve().parent / "conversation" / "web" / "assets"

# i18n: not-user-visible — prompt/tool-layer text.
WINDOWS_SHELL_NOTE = (
    "在 Windows 上 run_command 运行于 PowerShell（非 bash），禁止使用 <<'EOF' heredoc 或 && 连接命令，"
    "请改用 ; 与简洁单行命令或独立脚本；工具调用参数必须保持简短且为合法 JSON，"
    "切勿把大段原始文本或整份 CSV 塞进命令参数。"
)
# i18n: not-user-visible — prompt/tool-layer text.
POSIX_SHELL_NOTE = "运行命令时使用 POSIX shell（bash/sh），支持 &&、管道与 heredoc；Windows 专用命令不可用。"


@dataclass(frozen=True)
class ShellSpec:
    """How to launch a user command on the current platform."""

    argv: list[str]
    creationflags: int
    start_new_session: bool


def shell_spec(command: str) -> ShellSpec:
    """Return the platform-appropriate shell invocation for ``command``."""
    if IS_WINDOWS:
        script = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $OutputEncoding = [System.Text.Encoding]::UTF8; " + command
        argv = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script]
        # On real Windows these constants exist; the numeric fallbacks keep the
        # Windows branch intact when the module is imported elsewhere (e.g. tests).
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
        )
        start_new_session = False
    else:
        argv = ["/bin/sh", "-c", command]
        creationflags = 0
        start_new_session = True

    return ShellSpec(argv=argv, creationflags=creationflags, start_new_session=start_new_session)


# i18n: not-user-visible — prompt/tool-layer text.
def shell_flavor_note() -> str:
    """Describe the shell that ``run_command`` actually uses."""
    return WINDOWS_SHELL_NOTE if IS_WINDOWS else POSIX_SHELL_NOTE


def reveal_in_file_manager(path: Path) -> bool | None:
    """Select ``path`` in the native file manager.

    Returns ``True`` when the launcher process was spawned, ``False`` when the
    launch failed, and ``None`` when the platform has no launcher available so
    the caller can fall back to opening the containing folder itself.
    """
    if IS_MACOS:
        if shutil.which("open") is None:
            return None
        argv = ["open", "-R", str(path)]
    elif IS_WINDOWS:
        argv = ["explorer.exe", "/select,", str(path)]
    else:
        if shutil.which("xdg-open") is None:
            return None
        argv = ["xdg-open", str(path.parent)]

    try:
        subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=not IS_WINDOWS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0,
        )
    except OSError:
        return False
    return True


def app_icon_path() -> Path:
    """Return the best icon asset available for the current platform."""
    if IS_MACOS:
        icns = ASSETS_DIR / "firefly_avatar.icns"
        if icns.exists():
            return icns
        return ASSETS_DIR / "firefly_avatar.png"
    if IS_WINDOWS:
        return ASSETS_DIR / "firefly_avatar.ico"
    return ASSETS_DIR / "firefly_avatar.png"
