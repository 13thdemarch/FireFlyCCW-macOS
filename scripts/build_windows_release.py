"""Build Windows portable ZIP and Inno Setup installer artifacts for FireFlyCCW."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def read_project_version(repo_root: Path) -> str:
    data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"]).strip()


def run_checked(cmd: list[str], *, cwd: Path) -> str:
    result = subprocess.run(
        cmd,
        cwd=str(cwd),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    if result.returncode != 0:
        detail = (result.stdout or "") + "\n" + (result.stderr or "")
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(cmd)}\n{detail.strip()}")
    return result.stdout


def write_crlf(path: Path, text: str, *, encoding: str = "ascii") -> None:
    normalized = text.replace("\r\n", "\n").replace("\n", "\r\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(normalized.encode(encoding))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_wheel_and_requirements(repo_root: Path, staging_root: Path) -> tuple[Path, Path]:
    wheels_dir = staging_root / "wheels"
    if wheels_dir.exists():
        shutil.rmtree(wheels_dir)
    wheels_dir.mkdir(parents=True, exist_ok=True)

    run_checked(["uv", "build", "--wheel", "--out-dir", str(wheels_dir), "--no-sources"], cwd=repo_root)
    wheels = sorted(wheels_dir.glob("fireflyccw-*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"Expected 1 built wheel in {wheels_dir}, found {len(wheels)}")
    wheel_path = wheels[0]

    run_checked(
        [
            sys.executable,
            str(repo_root / "scripts" / "check_package.py"),
            "--source-root",
            str(repo_root),
            "--archive",
            str(wheel_path),
        ],
        cwd=repo_root,
    )

    requirements_text = run_checked(
        [
            "uv",
            "export",
            "--locked",
            "--no-dev",
            "--no-emit-project",
            "--no-hashes",
            "--format",
            "requirements.txt",
        ],
        cwd=repo_root,
    )
    requirements_path = staging_root / "requirements.lock.txt"
    write_crlf(requirements_path, requirements_text, encoding="utf-8")
    return wheel_path, requirements_path


def make_entry_launcher(*, mode: str) -> str:
    return (
        "@echo off\n"
        "setlocal\n"
        f"set \"FIREFLY_DIST_MODE={mode}\"\n"
        "call \"%~dp0app\\runtime-launcher.cmd\" %*\n"
        "exit /b %ERRORLEVEL%\n"
    )


def make_live2d_alias() -> str:
    return (
        "@echo off\n"
        "rem Compatibility alias for start-fireflyccw.cmd.\n"
        "call \"%~dp0start-fireflyccw.cmd\" %*\n"
        "exit /b %ERRORLEVEL%\n"
    )


def make_repair_launcher(*, mode: str) -> str:
    return (
        "@echo off\n"
        "setlocal\n"
        f"set \"FIREFLY_DIST_MODE={mode}\"\n"
        "set \"FIREFLY_FORCE_REPAIR=1\"\n"
        "set \"FIREFLY_SETUP_ONLY=1\"\n"
        "call \"%~dp0app\\runtime-launcher.cmd\"\n"
        "exit /b %ERRORLEVEL%\n"
    )


def make_open_logs_script(*, mode: str) -> str:
    if mode == "portable":
        return (
            "@echo off\n"
            "setlocal\n"
            "set \"LOG_DIR=%~dp0.fireflycw\\logs\"\n"
            "if defined FIREFLY_DATA_DIR set \"LOG_DIR=%FIREFLY_DATA_DIR%\\.fireflycw\\logs\"\n"
            "if not exist \"%LOG_DIR%\" mkdir \"%LOG_DIR%\" >nul 2>&1\n"
            "start \"\" explorer \"%LOG_DIR%\"\n"
            "exit /b 0\n"
        )
    return (
        "@echo off\n"
        "setlocal\n"
        "set \"LOG_DIR=%APPDATA%\\FireFlyCCW\\.fireflycw\\logs\"\n"
        "if defined FIREFLY_DATA_DIR set \"LOG_DIR=%FIREFLY_DATA_DIR%\\.fireflycw\\logs\"\n"
        "if not exist \"%LOG_DIR%\" mkdir \"%LOG_DIR%\" >nul 2>&1\n"
        "start \"\" explorer \"%LOG_DIR%\"\n"
        "exit /b 0\n"
    )


def make_user_guide(*, version: str, mode: str) -> str:
    if mode == "portable":
        data_desc = "当前解压目录内的 .fireflycw\\（绿色便携，换电脑直接拷贝整个文件夹即可）"
        log_desc = "当前目录内的 .fireflycw\\logs\\launcher.log（双击 open-logs.cmd 可直接打开）"
    else:
        data_desc = "%APPDATA%\\FireFlyCCW\\.fireflycw\\（卸载或覆盖升级不会删除你的聊天记录和配置）"
        log_desc = "%APPDATA%\\FireFlyCCW\\.fireflycw\\logs\\launcher.log（可在开始菜单点击 Open FireFlyCCW Logs）"
    return (
        f"FireFlyCCW v{version} ({'Windows 便携版' if mode == 'portable' else 'Windows 安装版'}) 使用说明\n"
        "============================================================\n\n"
        "1. 启动方法\n"
        "   - 便携版请先将压缩包完整解压到普通文件夹（不要在压缩包预览中直接双击）。\n"
        "   - 双击 start-fireflyccw.cmd（安装版可直接点桌面或开始菜单中的 FireFlyCCW 图标）。\n\n"
        "2. 首次启动自动安装依赖（需要联网）\n"
        "   - 第 1 步：若本机未安装 uv，会自动下载并安装 uv。\n"
        "   - 第 2 步：自动下载 Python 3.12 及所有运行依赖到程序自带的 .venv 目录。\n"
        "     首次下载约需数分钟，请耐心等待，不要关闭命令行窗口。\n"
        "   - 第 3 步：环境准备好后自动启动 Live2D 与三模式对话窗口，之后再次打开会直接跳过下载秒开。\n"
        "   - 打开界面无需先配置 API Key；进入软件后可在左下角「设置」里配置模型 API。\n\n"
        "3. 国内网络 / 代理说明\n"
        "   - 如果首次下载依赖较慢或超时，可先在终端设置环境变量后再运行：\n"
        "       set HTTPS_PROXY=http://127.0.0.1:你的代理端口\n"
        "       set UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple\n"
        "       start-fireflyccw.cmd\n\n"
        "4. 修复环境与日志反馈\n"
        "   - 数据目录：" + data_desc + "\n"
        "   - 日志目录：" + log_desc + "\n"
        "   - 若环境损坏或依赖异常，双击 repair-env.cmd 即可自动重建 .venv（不会删除聊天记录和配置）。\n"
        "   - 如遇启动失败，窗口会自动暂停并打印错误，请截图或将 launcher.log / desktop-error.log 提交至：\n"
        "     https://github.com/whereareme/FireFlyCCW/issues\n\n"
        "5. 许可与第三方资源声明\n"
        "   - 本项目自研代码采用 MIT License（见 LICENSE）。\n"
        "   - 随附 Live2D 模型与运行库受各自上游许可约束，详见 ATTRIBUTION.md 与 UPSTREAM-LICENSE。\n"
    )


def make_install_notice(version: str) -> str:
    return (
        f"FireFlyCCW v{version} Windows Installer\n"
        "------------------------------------------------------------\n\n"
        "What happens on first launch:\n"
        "1. If uv is not installed on this PC, FireFlyCCW automatically installs uv.\n"
        "2. FireFlyCCW automatically downloads Python 3.12 and locked runtime\n"
        "   dependencies into its private .venv directory (requires internet once).\n"
        "3. Subsequent launches reuse the local environment directly.\n\n"
        "User data & logs are stored in:\n"
        "  %APPDATA%\\FireFlyCCW\\.fireflycw\\\n"
        "Upgrading or uninstalling preserves your conversations and settings.\n\n"
        "Third-party assets:\n"
        "Bundled Live2D model and Cubism Core remain subject to their upstream\n"
        "licenses (see ATTRIBUTION.md and UPSTREAM-LICENSE; personal/non-commercial).\n"
    )


def populate_bundle(
    *,
    repo_root: Path,
    target_dir: Path,
    wheel_path: Path,
    requirements_path: Path,
    stamp_text: str,
    version: str,
    mode: str,
) -> None:
    if target_dir.exists():
        shutil.rmtree(target_dir)
    app_dir = target_dir / "app"
    app_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(wheel_path, app_dir / wheel_path.name)
    shutil.copy2(requirements_path, app_dir / "requirements.lock.txt")
    shutil.copy2(repo_root / ".python-version", app_dir / ".python-version")
    write_crlf(app_dir / "package-stamp.txt", stamp_text + "\n", encoding="ascii")

    runtime_launcher = (repo_root / "packaging" / "windows" / "runtime-launcher.cmd").read_text(
        encoding="ascii"
    )
    write_crlf(app_dir / "runtime-launcher.cmd", runtime_launcher, encoding="ascii")

    icon_src = repo_root / "src" / "fireflyccw" / "conversation" / "web" / "assets" / "firefly_avatar.ico"
    if not icon_src.is_file():
        raise FileNotFoundError(f"Missing application icon: {icon_src}")
    shutil.copy2(icon_src, app_dir / "firefly_avatar.ico")

    write_crlf(target_dir / "start-fireflyccw.cmd", make_entry_launcher(mode=mode), encoding="ascii")
    write_crlf(target_dir / "start-live2d.cmd", make_live2d_alias(), encoding="ascii")
    write_crlf(target_dir / "repair-env.cmd", make_repair_launcher(mode=mode), encoding="ascii")
    write_crlf(target_dir / "open-logs.cmd", make_open_logs_script(mode=mode), encoding="ascii")
    write_crlf(target_dir / "README-Windows.txt", make_user_guide(version=version, mode=mode), encoding="utf-8-sig")

    shutil.copy2(repo_root / "LICENSE", target_dir / "LICENSE")
    shutil.copy2(repo_root / "src" / "fireflyccw" / "live2d" / "ATTRIBUTION.md", target_dir / "ATTRIBUTION.md")
    shutil.copy2(
        repo_root / "src" / "fireflyccw" / "live2d" / "UPSTREAM-LICENSE",
        target_dir / "UPSTREAM-LICENSE",
    )
    if mode == "installed":
        write_crlf(target_dir / "INSTALL-NOTICE.txt", make_install_notice(version), encoding="ascii")


def create_portable_zip(portable_dir: Path, zip_path: Path, *, root_folder_name: str) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for file_path in sorted(portable_dir.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(portable_dir).as_posix()
                archive.write(file_path, f"{root_folder_name}/{rel}")
    return zip_path


def find_iscc() -> Path | None:
    found = shutil.which("iscc")
    if found:
        return Path(found)
    for candidate in (
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"),
        Path(r"C:\Program Files\Inno Setup 6\ISCC.exe"),
    ):
        if candidate.is_file():
            return candidate
    return None


def build_installer(
    *,
    repo_root: Path,
    installer_staging_dir: Path,
    output_dir: Path,
    version: str,
    require_installer: bool,
) -> Path | None:
    iscc = find_iscc()
    if iscc is None:
        if require_installer:
            raise RuntimeError("Inno Setup compiler (ISCC.exe) was not found.")
        print("[build_windows_release] Inno Setup (ISCC.exe) not found; skipping .exe installer build.")
        return None

    output_base = f"FireFlyCCW-v{version}-windows-setup"
    iss_path = repo_root / "packaging" / "windows" / "fireflyccw.iss"
    run_checked(
        [
            str(iscc),
            f"/DMyAppVersion={version}",
            f"/DSourceDir={installer_staging_dir.resolve()}",
            f"/DOutputDir={output_dir.resolve()}",
            f"/DOutputBaseFilename={output_base}",
            str(iss_path),
        ],
        cwd=repo_root,
    )
    installer_path = output_dir / f"{output_base}.exe"
    if not installer_path.is_file():
        raise RuntimeError(f"Expected installer was not created: {installer_path}")
    return installer_path


def write_checksums(output_dir: Path, files: list[Path]) -> Path:
    lines = [f"{sha256_file(path)}  {path.name}" for path in files if path.is_file()]
    checksum_path = output_dir / "SHA256SUMS.txt"
    checksum_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return checksum_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build FireFlyCCW Windows portable ZIP and installer.")
    parser.add_argument("--source-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "dist" / "release")
    parser.add_argument("--staging-dir", type=Path, default=REPO_ROOT / "dist" / "staging")
    parser.add_argument("--require-installer", action="store_true", help="Fail if Inno Setup (ISCC.exe) is unavailable.")
    args = parser.parse_args()

    repo_root = args.source_root.resolve()
    output_dir = args.output_dir.resolve()
    staging_dir = args.staging_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    version = read_project_version(repo_root)
    wheel_path, requirements_path = build_wheel_and_requirements(repo_root, staging_dir)

    stamp_hash = hashlib.sha256(
        (sha256_file(wheel_path) + ":" + sha256_file(requirements_path)).encode("ascii")
    ).hexdigest()[:12]
    stamp_text = f"{version}-{stamp_hash}"

    portable_dir = staging_dir / "portable"
    populate_bundle(
        repo_root=repo_root,
        target_dir=portable_dir,
        wheel_path=wheel_path,
        requirements_path=requirements_path,
        stamp_text=stamp_text,
        version=version,
        mode="portable",
    )
    portable_zip = create_portable_zip(
        portable_dir,
        output_dir / f"FireFlyCCW-v{version}-windows-portable.zip",
        root_folder_name=f"FireFlyCCW-v{version}-portable",
    )

    installer_dir = staging_dir / "installer"
    populate_bundle(
        repo_root=repo_root,
        target_dir=installer_dir,
        wheel_path=wheel_path,
        requirements_path=requirements_path,
        stamp_text=stamp_text,
        version=version,
        mode="installed",
    )
    installer_exe = build_installer(
        repo_root=repo_root,
        installer_staging_dir=installer_dir,
        output_dir=output_dir,
        version=version,
        require_installer=args.require_installer,
    )

    artifacts = [portable_zip]
    if installer_exe is not None:
        artifacts.append(installer_exe)
    checksum_path = write_checksums(output_dir, artifacts)

    print(f"Built portable package: {portable_zip} ({portable_zip.stat().st_size:,} bytes)")
    if installer_exe is not None:
        print(f"Built installer:        {installer_exe} ({installer_exe.stat().st_size:,} bytes)")
    print(f"Checksums:              {checksum_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
