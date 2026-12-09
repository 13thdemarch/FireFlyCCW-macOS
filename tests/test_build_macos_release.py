"""Shape tests for the macOS launcher, bundle and release script.

These run on every OS: they never execute ``sips``/``iconutil``/``hdiutil`` and
never build a real ``.app`` or ``.dmg``. Anything that only makes sense on macOS
is gated with ``sys.platform``.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

INFO_PLIST = ROOT / "packaging/macos/Info.plist"
LAUNCHER = ROOT / "packaging/macos/runtime-launcher.sh"
START_COMMAND = ROOT / "start-fireflyccw.command"


def test_info_plist_is_valid_and_not_agent_only():
    data = plistlib.loads(INFO_PLIST.read_bytes())
    assert data["CFBundleIdentifier"] == "com.fireflyccw.app"
    assert data["NSHighResolutionCapable"] is True
    assert "LSUIElement" not in data


def test_info_plist_bundle_identity_and_icon():
    data = plistlib.loads(INFO_PLIST.read_bytes())
    assert data["CFBundleName"] == "FireFlyCCW"
    assert data["CFBundleDisplayName"] == "FireFlyCCW"
    assert data["CFBundleExecutable"] == "FireFlyCCW"
    assert data["CFBundlePackageType"] == "APPL"
    assert data["CFBundleIconFile"] == "firefly"
    assert data["LSMinimumSystemVersion"] == "14.0"


def test_launcher_pins_python_312():
    text = LAUNCHER.read_text(encoding="utf-8")
    assert "3.12" in text
    assert "python/bin/python3.12" in text
    assert "fireflyccw desktop" in text


def test_launcher_execs_only_the_venv_python():
    text = LAUNCHER.read_text(encoding="utf-8")
    exec_lines = [line.strip() for line in text.splitlines() if line.strip().startswith("exec ")]
    assert exec_lines == [
        'exec >>"$LOG" 2>&1',
        'exec "$VENV_PYTHON" -m fireflyccw.cli desktop "$@"',
    ]


def test_launchers_never_eval_or_run_remote_scripts():
    for path in (LAUNCHER, START_COMMAND):
        text = path.read_text(encoding="utf-8")
        assert "eval " not in text
        assert "bash -c" not in text
        assert "sh -c" not in text
        assert "curl" not in text or "curl -LsSf https://astral.sh/uv/install.sh" in text
        assert "| sh" not in text


def test_launcher_uses_the_bundled_runtime_and_logs():
    text = LAUNCHER.read_text(encoding="utf-8")
    assert "../Resources" in text
    assert 'RUNTIME="$RESOURCES/runtime"' in text
    assert '"$RUNTIME/uv"' in text
    assert "python/bin/python3.12" in text
    assert "3.12" in text
    assert "requirements.lock.txt" in text
    assert "package-stamp.txt" in text
    assert "launcher.log" in text
    assert "fireflyccw.cli desktop" in text
    # The launcher must not bootstrap a runtime over the network itself.
    assert "curl" not in text
    assert "pip install uv" not in text


def test_launcher_verifies_the_python_version_it_was_built_for():
    text = LAUNCHER.read_text(encoding="utf-8")
    assert "(3, 12)" in text


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX launcher syntax check")
def test_launcher_and_start_command_are_valid_posix_shell():
    if shutil.which("bash") is None:
        pytest.skip("bash is not installed")
    for path in (LAUNCHER, START_COMMAND):
        result = subprocess.run(
            ["bash", "-n", str(path)],
            text=True,
            capture_output=True,
            timeout=30,
        )
        assert result.returncode == 0, f"{path} is not valid shell:\n{result.stderr}"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX launcher fallback")
def test_launcher_falls_back_to_tmpdir_when_home_is_unwritable(tmp_path):
    if shutil.which("bash") is None:
        pytest.skip("bash is not installed")
    macos_dir = tmp_path / "FireFlyCCW.app/Contents/MacOS"
    macos_dir.mkdir(parents=True)
    (tmp_path / "FireFlyCCW.app/Contents/Resources").mkdir()
    entry = macos_dir / "FireFlyCCW"
    shutil.copy2(LAUNCHER, entry)

    tmpdir = tmp_path / "tmp"
    env = {
        "HOME": "/dev/null",
        "TMPDIR": str(tmpdir),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
    }
    result = subprocess.run(
        ["bash", str(entry)],
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode != 0
    log = tmpdir / "fireflyccw-logs/launcher.log"
    assert log.is_file()
    assert "incomplete" in log.read_text(encoding="utf-8")


def test_start_script_never_pipes_curl_into_a_shell():
    text = START_COMMAND.read_text(encoding="utf-8")
    assert "curl" not in text or "| sh" not in text


def test_start_script_prints_the_uv_install_line_instead_of_running_it():
    text = START_COMMAND.read_text(encoding="utf-8")
    assert "astral.sh/uv/install.sh" in text
    assert "| sh" not in text
    assert "uv sync --locked" in text
    assert "fireflyccw desktop" in text


@pytest.mark.skipif(sys.platform == "win32", reason="executable bit is POSIX-only")
def test_entry_points_are_executable():
    assert LAUNCHER.stat().st_mode & 0o111
    assert START_COMMAND.stat().st_mode & 0o111


def test_build_script_dry_run_prints_the_plan(capsys, monkeypatch):
    import sys

    from scripts import build_macos_release as b

    monkeypatch.setattr(sys, "platform", "darwin")
    assert b.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "FireFlyCCW.app" in out and ".dmg" in out


def test_build_script_dry_run_writes_nothing(tmp_path, monkeypatch, capsys):
    import sys

    from scripts import build_macos_release as b

    monkeypatch.setattr(sys, "platform", "darwin")
    dist = tmp_path / "dist"
    assert b.main(["--dry-run", "--dist-dir", str(dist)]) == 0
    assert "3.12" in capsys.readouterr().out
    assert not dist.exists()


def test_start_command_syncs_the_macos_extra():
    text = START_COMMAND.read_text(encoding="utf-8")
    assert "uv sync --locked --inexact --extra macos --python 3.12" in text


def test_export_requirements_includes_the_macos_extra(tmp_path, monkeypatch):
    from scripts import build_macos_release as b

    calls = []

    def fake_run(cmd, cwd=None):
        calls.append((list(cmd), cwd))
        return "pyobjc==13.1\n"

    monkeypatch.setattr(b, "_run", fake_run)
    dest = tmp_path / "requirements.lock.txt"
    b._export_requirements(tmp_path, Path("/usr/bin/uv"), dest)

    cmd, cwd = calls[0]
    assert cwd == tmp_path
    assert "--no-dev" in cmd
    assert "--extra" in cmd
    assert cmd[cmd.index("--extra") + 1] == "macos"
    assert dest.read_text(encoding="utf-8") == "pyobjc==13.1\n"


def test_build_script_refuses_to_run_off_darwin(capsys, monkeypatch):
    import sys

    from scripts import build_macos_release as b

    monkeypatch.setattr(sys, "platform", "linux")
    assert b.main(["--dry-run"]) == 1
    captured = capsys.readouterr()
    assert "only runs on macOS" in captured.err
    assert "sys.platform" in captured.err
    assert "darwin" in captured.err
    assert "FireFlyCCW.app" not in captured.out


def test_render_info_plist_uses_the_project_version():
    from scripts import build_macos_release as b

    version = b.read_project_version(ROOT)
    data = plistlib.loads(b.render_info_plist(version))
    assert data["CFBundleShortVersionString"] == version
    assert data["CFBundleVersion"] == version
    assert data["NSHighResolutionCapable"] is True
    assert "LSUIElement" not in data


def test_build_app_assembles_the_bundle_layout(tmp_path, monkeypatch):
    from scripts import build_macos_release as b

    monkeypatch.setattr(b, "find_uv", lambda: Path("/usr/bin/uv"))

    def fake_wheel(repo_root, uv, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        wheel = out_dir / "fireflyccw-0.0.0-py3-none-any.whl"
        wheel.write_bytes(b"wheel")
        return wheel

    def fake_requirements(repo_root, uv, dest):
        dest.write_text("pyside6==6.10.3\n", encoding="utf-8")
        return dest

    def fake_runtime(runtime_dir, python_version, uv):
        runtime_dir.mkdir(parents=True, exist_ok=True)
        (runtime_dir / "uv").write_text("uv", encoding="utf-8")
        (runtime_dir / "python").mkdir()
        return runtime_dir

    def fake_icns(png, dest):
        dest.write_bytes(b"icns")
        return dest

    # Force the sips fallback: the committed .icns would otherwise be copied.
    monkeypatch.setattr(b, "ICON_ICNS", Path("does-not-exist.icns"))

    monkeypatch.setattr(b, "_build_wheel", fake_wheel)
    monkeypatch.setattr(b, "_export_requirements", fake_requirements)
    monkeypatch.setattr(b, "_bundle_runtime", fake_runtime)
    monkeypatch.setattr(b, "make_icns", fake_icns)

    app = b.build_app(tmp_path / "FireFlyCCW.app", repo_root=ROOT)

    assert app == tmp_path / "FireFlyCCW.app"
    entry = app / "Contents/MacOS/FireFlyCCW"
    assert entry.read_text(encoding="utf-8") == LAUNCHER.read_text(encoding="utf-8")
    assert entry.stat().st_mode & 0o111
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    assert info["CFBundleIdentifier"] == "com.fireflyccw.app"
    assert info["CFBundleShortVersionString"] == b.read_project_version(ROOT)
    resources = app / "Contents/Resources"
    assert (resources / "firefly.icns").read_bytes() == b"icns"
    assert (resources / "requirements.lock.txt").is_file()
    assert (resources / "package-stamp.txt").read_text(encoding="ascii").startswith(
        b.read_project_version(ROOT)
    )
    assert list((resources / "wheel").glob("fireflyccw-*.whl"))


@pytest.mark.skipif(sys.platform == "win32", reason="symlink staging is POSIX-only")
def test_promote_python_tree_dereferences_a_symlinked_staging_tree(tmp_path):
    from scripts import build_macos_release as b

    staging_root = tmp_path / "staging"
    real_tree = staging_root / "store/cpython-3.12.9-macos-arm64-none"
    (real_tree / "bin").mkdir(parents=True)
    python = real_tree / "bin/python3.12"
    python.write_text("#!/bin/sh\n", encoding="utf-8")
    python.chmod(0o755)
    (real_tree / "lib").mkdir()
    (real_tree / "lib/marker.txt").write_text("ok", encoding="utf-8")

    installed = staging_root / "cpython-3.12.9-macos-arm64-none"
    installed.symlink_to(real_tree, target_is_directory=True)

    dest = tmp_path / "bundle/runtime/python"
    b._promote_python_tree(installed, dest)
    assert not dest.is_symlink()
    promoted = dest / "bin/python3.12"
    assert promoted.is_file()
    assert not promoted.is_symlink()
    assert promoted.stat().st_mode & 0o111

    shutil.rmtree(staging_root)
    assert promoted.is_file()
    assert (dest / "lib/marker.txt").read_text(encoding="utf-8") == "ok"


def test_bundle_runtime_moves_python_to_the_launcher_path(tmp_path, monkeypatch):
    from scripts import build_macos_release as b

    runtime_dir = tmp_path / "Resources/runtime"
    uv = tmp_path / "uv-bin"
    uv.write_text("uv", encoding="utf-8")
    calls: list[list[str]] = []

    def fake_run(cmd, cwd=None):
        calls.append([str(part) for part in cmd])
        if "install" in cmd and "python" in cmd:
            install_dir = Path(cmd[cmd.index("--install-dir") + 1])
            real_tree = install_dir / "_store" / "cpython-3.12.9-macos-arm64-none"
            python_bin = real_tree / "bin"
            python_bin.mkdir(parents=True)
            (python_bin / "python3.12").write_text("", encoding="utf-8")
            entry = install_dir / "cpython-3.12.9-macos-arm64-none"
            if sys.platform == "win32":
                shutil.copytree(real_tree, entry)
            else:
                entry.symlink_to(real_tree, target_is_directory=True)
        return ""

    monkeypatch.setattr(b, "_run", fake_run)
    b._bundle_runtime(runtime_dir, "3.12", uv)

    assert (runtime_dir / "python/bin/python3.12").is_file()
    assert not (runtime_dir / "python").is_symlink()
    assert not (runtime_dir / "python/bin/python3.12").is_symlink()
    assert (runtime_dir / "uv").is_file()
    # The staged cpython-* wrapper directory must not survive as an extra level.
    assert not (runtime_dir / "python/python").exists()
    assert calls and "--install-dir" in calls[0]


def test_make_dmg_shells_out_to_hdiutil(tmp_path, monkeypatch):
    from scripts import build_macos_release as b

    calls: list[list[str]] = []
    app = tmp_path / "FireFlyCCW.app"
    app.mkdir()
    dest = tmp_path / "FireFlyCCW.dmg"

    def fake_run(cmd):
        calls.append([str(part) for part in cmd])
        if "hdiutil" in str(cmd[0]):
            dest.write_bytes(b"dmg")
        return ""

    monkeypatch.setattr(b, "_run", fake_run)
    assert b.make_dmg(app, dest) == dest
    assert calls
    cmd = calls[-1]
    assert cmd[0] == "hdiutil"
    assert cmd[1] == "create"
    assert "FireFlyCCW" in cmd
    assert str(dest) in cmd
    assert "UDZO" in cmd


def test_build_app_copies_the_committed_squircle_icns(tmp_path, monkeypatch):
    from scripts import build_macos_release as b

    monkeypatch.setattr(b, "find_uv", lambda: Path("/usr/bin/uv"))

    def fake_wheel(repo_root, uv, out_dir):
        out_dir.mkdir(parents=True, exist_ok=True)
        wheel = out_dir / "fireflyccw-0.0.0-py3-none-any.whl"
        wheel.write_bytes(b"wheel")
        return wheel

    def fake_requirements(repo_root, uv, dest):
        dest.write_text("pyside6==6.10.3\n", encoding="utf-8")
        return dest

    def fake_runtime(runtime_dir, python_version, uv):
        runtime_dir.mkdir(parents=True, exist_ok=True)
        (runtime_dir / "uv").write_text("uv", encoding="utf-8")
        (runtime_dir / "python").mkdir()
        return runtime_dir

    def explode(*_args, **_kwargs):
        raise AssertionError("make_icns must not run when the .icns is committed")

    monkeypatch.setattr(b, "_build_wheel", fake_wheel)
    monkeypatch.setattr(b, "_export_requirements", fake_requirements)
    monkeypatch.setattr(b, "_bundle_runtime", fake_runtime)
    monkeypatch.setattr(b, "make_icns", explode)

    app = b.build_app(tmp_path / "FireFlyCCW.app", repo_root=ROOT)

    copied = (app / "Contents/Resources/firefly.icns").read_bytes()
    assert copied == (ROOT / b.ICON_ICNS).read_bytes()
    assert copied[:4] == b"icns"


def test_macos_icon_asset_is_a_committed_squircle_icns():
    # Rendered by scripts/make_macos_icon.py: 824 px artwork on a 1024 px canvas,
    # so the 512@2x variant alone accounts for most of the bytes.
    icns = ROOT / "src/fireflyccw/conversation/web/assets/firefly_avatar.icns"
    assert icns.is_file()
    assert icns.read_bytes()[:4] == b"icns"
    assert 200 * 1024 < icns.stat().st_size < 3 * 1024 * 1024


def test_architecture_guard_allows_arm64_and_opt_in_x86_64():
    from scripts import build_macos_release as b

    assert b.architecture_error("arm64", allow_x86_64=False) is None
    assert b.architecture_error("aarch64", allow_x86_64=False) is None
    refusal = b.architecture_error("x86_64", allow_x86_64=False)
    assert refusal is not None and "Apple Silicon" in refusal
    assert b.architecture_error("x86_64", allow_x86_64=True) is None


def test_build_script_refuses_an_intel_host_before_writing_anything(tmp_path, monkeypatch, capsys):
    from scripts import build_macos_release as b

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(b, "host_machine", lambda: "x86_64")
    dist = tmp_path / "dist"

    assert b.main(["--dist-dir", str(dist)]) == 1
    captured = capsys.readouterr()
    assert "Apple Silicon" in captured.err
    assert "--allow-x86_64" in captured.err
    assert not dist.exists()


def test_build_script_dry_run_warns_about_an_intel_host(tmp_path, monkeypatch, capsys):
    from scripts import build_macos_release as b

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(b, "host_machine", lambda: "x86_64")

    assert b.main(["--dry-run", "--dist-dir", str(tmp_path / "dist")]) == 0
    captured = capsys.readouterr()
    assert "warning:" in captured.err
    assert "x86_64" in captured.out
    assert "Apple Silicon" in captured.out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX launcher run")
def test_start_command_logs_outside_the_checkout(tmp_path):
    if shutil.which("bash") is None:
        pytest.skip("bash is not installed")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    entry = checkout / "start-fireflyccw.command"
    shutil.copy2(START_COMMAND, entry)
    (checkout / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (checkout / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    home = tmp_path / "home"
    home.mkdir()

    result = subprocess.run(
        ["bash", str(entry)],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin", "TMPDIR": str(tmp_path / "tmp")},
        text=True,
        capture_output=True,
        timeout=60,
    )

    assert result.returncode == 1
    log = home / "Library/Logs/FireFlyCCW/launcher.log"
    assert log.is_file()
    assert "uv was not found" in log.read_text(encoding="utf-8")
    assert not (checkout / ".fireflycw").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX launcher run")
def test_start_command_falls_back_to_tmpdir_when_home_is_unwritable(tmp_path):
    if shutil.which("bash") is None:
        pytest.skip("bash is not installed")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    entry = checkout / "start-fireflyccw.command"
    shutil.copy2(START_COMMAND, entry)
    (checkout / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    (checkout / "uv.lock").write_text("version = 1\n", encoding="utf-8")
    tmpdir = tmp_path / "tmp"

    result = subprocess.run(
        ["bash", str(entry)],
        env={"HOME": "/dev/null", "PATH": "/usr/bin:/bin", "TMPDIR": str(tmpdir)},
        text=True,
        capture_output=True,
        timeout=60,
    )

    assert result.returncode == 1
    log = tmpdir / "fireflyccw/launcher.log"
    assert log.is_file()
    assert "uv was not found" in log.read_text(encoding="utf-8")
