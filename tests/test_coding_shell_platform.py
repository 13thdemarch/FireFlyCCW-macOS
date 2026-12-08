"""The coding shell must delegate its launcher choice to platform_support."""

import sys
from pathlib import Path

import pytest

from fireflyccw import platform_support
from fireflyccw.coding import shell as coding_shell


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell behavior")
def test_run_command_executes_through_posix_shell(tmp_path: Path):
    ok = coding_shell.run_shell_process("printf hi", cwd=str(tmp_path), workspace_root=tmp_path)
    assert ok["output"].strip() == "hi"
    assert ok["exit_code"] == 0

    bad = coding_shell.run_shell_process("false", cwd=str(tmp_path), workspace_root=tmp_path)
    assert bad["exit_code"] != 0


def test_run_command_uses_platform_shell_spec(monkeypatch, tmp_path: Path):
    seen = []
    real = platform_support.shell_spec

    def recording_spec(command):
        seen.append(command)
        return real(command)

    monkeypatch.setattr(platform_support, "shell_spec", recording_spec)
    coding_shell.run_shell_process("printf hi", cwd=str(tmp_path), workspace_root=tmp_path)
    assert seen == ["printf hi"]


def test_background_manager_uses_platform_shell_spec(monkeypatch, tmp_path: Path):
    from fireflyccw.coding.background import BackgroundProcessManager

    seen = []
    real = platform_support.shell_spec

    def recording_spec(command):
        seen.append(command)
        return real(command)

    monkeypatch.setattr(platform_support, "shell_spec", recording_spec)
    manager = BackgroundProcessManager()
    try:
        result = manager.start("printf hi", workspace_root=tmp_path, startup_wait=1.0)
        assert result["output"].strip() == "hi"
    finally:
        manager.shutdown_all()
    assert seen == ["printf hi"]
