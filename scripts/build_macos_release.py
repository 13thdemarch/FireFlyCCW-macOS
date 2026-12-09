"""Assemble a double-clickable FireFlyCCW.app and .dmg on macOS.

Mirrors ``scripts/build_windows_release.py``: the bundle is not a frozen binary.
It carries a standalone CPython 3.12, a copy of ``uv``, the application wheel
and a ``requirements.lock.txt``; the first launch creates a private virtualenv
with ``packaging/macos/runtime-launcher.sh``. This keeps ``sys.executable``
valid for the in-app restart action and keeps the ``pyproject.toml``-based data
root detection working.

Usage:
    uv run python scripts/build_macos_release.py --dry-run
    uv run python scripts/build_macos_release.py --dist-dir dist

The script only writes inside the caller-selected output directories. It never
signs, notarizes or uploads anything.
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import plistlib
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

APP_NAME = "FireFlyCCW"
BUNDLE_ID = "com.fireflyccw.app"
DMG_VOLUME_NAME = "FireFlyCCW"
ICON_NAME = "firefly.icns"
ICON_SOURCE = Path("src/fireflyccw/conversation/web/assets/firefly_avatar.png")
#: Rendered by scripts/make_macos_icon.py; preferred over a fresh square render.
ICON_ICNS = Path("src/fireflyccw/conversation/web/assets/firefly_avatar.icns")
LAUNCHER_SOURCE = Path("packaging/macos/runtime-launcher.sh")
INFO_PLIST_SOURCE = Path("packaging/macos/Info.plist")
MIN_SYSTEM_VERSION = "14.0"
DEFAULT_PYTHON_VERSION = "3.12"

# Canonical iconset sizes: these cover the 16/32/64/128/256/512 px renderings
# (the 64/128/256/512 px files are the @2x variants of 32/64/128/256).
ICONSET_SIZES = (16, 32, 128, 256, 512)


def read_project_version(repo_root: Path = REPO_ROOT) -> str:
    data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"]).strip()


def render_info_plist(version: str, *, repo_root: Path = REPO_ROOT) -> bytes:
    """Return the bundle Info.plist with the project version substituted."""
    data = plistlib.loads((repo_root / INFO_PLIST_SOURCE).read_bytes())
    data["CFBundleShortVersionString"] = version
    data["CFBundleVersion"] = version
    data.pop("LSUIElement", None)
    return plistlib.dumps(data)


def host_machine() -> str:
    """Return the machine architecture of the build host (``arm64``/``x86_64``)."""
    return platform.machine()


def architecture_error(machine: str, *, allow_x86_64: bool) -> str | None:
    """Return a refusal message for unsupported hosts, or ``None`` when allowed.

    The bundle carries the host's standalone CPython, so an Intel build is
    Intel-only. Building on Apple Silicon is the supported path; an explicit
    opt-in keeps an Intel-only artifact possible for testing.
    """
    if machine == "x86_64" and not allow_x86_64:
        return (
            "Refusing to build on an Intel (x86_64) host: this produces an "
            "Intel-only .app. Build the release on Apple Silicon (arm64), or "
            "pass --allow-x86_64 to build an Intel-only bundle anyway."
        )
    return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(cmd: list[str], *, cwd: Path | None = None) -> str:
    result = subprocess.run(
        [str(part) for part in cmd],
        cwd=str(cwd) if cwd is not None else None,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )
    if result.returncode != 0:
        detail = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(map(str, cmd))}\n{detail}")
    return result.stdout


def find_uv() -> Path:
    candidates: list[Path] = []
    which_uv = shutil.which("uv")
    if which_uv:
        candidates.append(Path(which_uv))
    candidates.extend(
        [
            Path.home() / ".local" / "bin" / "uv",
            Path.home() / ".cargo" / "bin" / "uv",
            Path("/opt/homebrew/bin/uv"),
            Path("/usr/local/bin/uv"),
        ]
    )
    for candidate in candidates:
        if candidate.is_file() and candidate.name == "uv":
            return candidate.resolve()
    raise RuntimeError(
        "Could not locate a native uv binary to bundle. Install uv from "
        "https://docs.astral.sh/uv/getting-started/installation/ and retry."
    )


def _build_wheel(repo_root: Path, uv: Path, out_dir: Path) -> Path:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    _run([uv, "build", "--wheel", "--out-dir", out_dir, "--no-sources"], cwd=repo_root)
    wheels = sorted(out_dir.glob("fireflyccw-*.whl"))
    if len(wheels) != 1:
        raise RuntimeError(f"Expected exactly one built wheel in {out_dir}, found {len(wheels)}")
    wheel = wheels[0]
    _run(
        [
            sys.executable,
            repo_root / "scripts" / "check_package.py",
            "--source-root",
            repo_root,
            "--archive",
            wheel,
        ],
        cwd=repo_root,
    )
    return wheel


def _export_requirements(repo_root: Path, uv: Path, dest: Path) -> Path:
    text = _run(
        [
            uv,
            "export",
            "--locked",
            "--no-dev",
            "--extra",
            "macos",
            "--no-emit-project",
            "--no-hashes",
            "--format",
            "requirements.txt",
        ],
        cwd=repo_root,
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return dest


def _promote_python_tree(source: Path, dest: Path) -> Path:
    """Copy a resolved CPython tree into the bundle, dereferencing symlinks.

    ``uv python install --install-dir`` can leave the ``cpython-*`` entry as a
    symlink to the real tree (often inside the temporary staging directory).
    Moving that entry would ship a dangling link, so copy the resolved tree.
    """
    source = Path(source).resolve()
    dest = Path(dest)
    if not source.is_dir():
        raise RuntimeError(f"Standalone Python tree not found: {source}")
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(source, dest, symlinks=False)
    executable = dest / "bin" / "python3.12"
    if not executable.is_file():
        raise RuntimeError(f"Standalone Python executable not found at {executable}")
    return dest


def _bundle_runtime(runtime_dir: Path, python_version: str, uv: Path) -> Path:
    """Copy uv and a standalone CPython next to the launcher's expected paths."""
    if runtime_dir.exists():
        shutil.rmtree(runtime_dir)
    runtime_dir.mkdir(parents=True, exist_ok=True)

    bundled_uv = runtime_dir / "uv"
    shutil.copy2(uv, bundled_uv)
    bundled_uv.chmod(0o755)

    python_dir = runtime_dir / "python"
    with tempfile.TemporaryDirectory(dir=runtime_dir.parent) as staging:
        staging_root = Path(staging) / "python"
        _run(
            [
                uv,
                "python",
                "install",
                "--install-dir",
                staging_root,
                "--managed-python",
                "--no-bin",
                python_version,
            ]
        )
        installed = sorted(
            child
            for child in staging_root.iterdir()
            if child.is_dir() and child.name.startswith(f"cpython-{python_version}")
        )
        if not installed:
            raise RuntimeError(
                f"Standalone Python {python_version} was not found under {staging_root} "
                "after uv python install."
            )
        _promote_python_tree(installed[0], python_dir)
    return runtime_dir


def make_icns(png: Path, dest: Path) -> Path:
    """Build a .icns from a PNG with the macOS-provided sips and iconutil."""
    png = Path(png)
    dest = Path(dest)
    if not png.is_file():
        raise FileNotFoundError(f"Missing icon source: {png}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
        iconset = Path(staging) / f"{dest.stem}.iconset"
        iconset.mkdir()
        for size in ICONSET_SIZES:
            for scale, suffix in ((1, ""), (2, "@2x")):
                pixels = size * scale
                out = iconset / f"icon_{size}x{size}{suffix}.png"
                _run(["sips", "-z", str(pixels), str(pixels), png, "--out", out])
        _run(["iconutil", "-c", "icns", iconset, "-o", dest])
    return dest


def build_app(app_dir: Path, *, repo_root: Path = REPO_ROOT, python_version: str = DEFAULT_PYTHON_VERSION) -> Path:
    """Assemble ``app_dir`` (usually dist/FireFlyCCW.app) and return it."""
    app_dir = Path(app_dir)
    if app_dir.exists():
        shutil.rmtree(app_dir)

    contents = app_dir / "Contents"
    macos_dir = contents / "MacOS"
    resources_dir = contents / "Resources"
    macos_dir.mkdir(parents=True)
    resources_dir.mkdir(parents=True)

    entry = macos_dir / APP_NAME
    shutil.copy2(repo_root / LAUNCHER_SOURCE, entry)
    entry.chmod(0o755)

    version = read_project_version(repo_root)
    (contents / "Info.plist").write_bytes(render_info_plist(version, repo_root=repo_root))

    uv = find_uv()
    wheel = _build_wheel(repo_root, uv, resources_dir / "wheel")
    _export_requirements(repo_root, uv, resources_dir / "requirements.lock.txt")
    # The launcher compares this stamp with the virtualenv's copy so an
    # installed .app that gets replaced refreshes its environment.
    stamp = f"{version}-{sha256_file(wheel)[:12]}"
    (resources_dir / "package-stamp.txt").write_text(stamp + "\n", encoding="ascii")
    _bundle_runtime(resources_dir / "runtime", python_version, uv)
    committed_icns = repo_root / ICON_ICNS
    if committed_icns.is_file():
        shutil.copyfile(committed_icns, resources_dir / ICON_NAME)
    else:
        make_icns(repo_root / ICON_SOURCE, resources_dir / ICON_NAME)
    return app_dir


def make_dmg(app: Path, dest: Path) -> Path:
    app = Path(app)
    dest = Path(dest)
    if not app.is_dir():
        raise FileNotFoundError(f"Missing app bundle: {app}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    _run(
        [
            "hdiutil",
            "create",
            "-volname",
            DMG_VOLUME_NAME,
            "-srcfolder",
            app,
            "-ov",
            "-format",
            "UDZO",
            dest,
        ]
    )
    print(f"SHA-256: {sha256_file(dest)}")
    return dest


def _plan(*, repo_root: Path, dist_dir: Path, app_dir: Path, python_version: str) -> list[str]:
    resources = app_dir / "Contents" / "Resources"
    return [
        "FireFlyCCW macOS release plan",
        f"  app bundle:  {app_dir}",
        f"  disk image:  {dist_dir / 'FireFlyCCW.dmg'}",
        f"  entry point: {app_dir / 'Contents' / 'MacOS' / APP_NAME}",
        f"  info plist:  {app_dir / 'Contents' / 'Info.plist'}",
        f"  icon:        {resources / ICON_NAME}",
        f"  wheel:       {resources / 'wheel'}",
        f"  runtime:     {resources / 'runtime'} (uv + standalone Python {python_version})",
        f"  python:      {python_version}",
        f"  host arch:   {host_machine()} (build releases on Apple Silicon)",
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build a FireFlyCCW .app and .dmg for macOS.",
        epilog=(
            "Build releases on Apple Silicon (arm64): the bundle embeds the host's "
            "standalone Python, so an Intel build is Intel-only and is refused "
            "unless --allow-x86_64 is given."
        ),
    )
    parser.add_argument("--source-root", type=Path, default=REPO_ROOT)
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=REPO_ROOT / "dist",
        help="Directory that receives FireFlyCCW.app (by default) and FireFlyCCW.dmg.",
    )
    parser.add_argument(
        "--app-dir",
        type=Path,
        default=None,
        help="Exact .app path to create (default: <dist-dir>/FireFlyCCW.app).",
    )
    parser.add_argument("--python-version", default=DEFAULT_PYTHON_VERSION)
    parser.add_argument(
        "--allow-x86_64",
        action="store_true",
        help="Build on an Intel host anyway (produces an Intel-only .app).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print the destinations and exit.")
    args = parser.parse_args(argv)

    if sys.platform != "darwin":
        print(
            f"build_macos_release.py only runs on macOS (sys.platform is {sys.platform!r}, "
            "expected 'darwin'). Build the Windows artifacts with "
            "scripts/build_windows_release.py instead.",
            file=sys.stderr,
        )
        return 1

    repo_root = Path(args.source_root).resolve()
    dist_dir = Path(args.dist_dir).resolve()
    app_dir = Path(args.app_dir).resolve() if args.app_dir else dist_dir / f"{APP_NAME}.app"

    refusal = architecture_error(host_machine(), allow_x86_64=args.allow_x86_64)
    if args.dry_run:
        if refusal:
            print(f"warning: {refusal}", file=sys.stderr)
        print("\n".join(_plan(repo_root=repo_root, dist_dir=dist_dir, app_dir=app_dir, python_version=args.python_version)))
        return 0
    if refusal:
        print(f"error: {refusal}", file=sys.stderr)
        return 1

    try:
        dist_dir.mkdir(parents=True, exist_ok=True)
        built_app = build_app(app_dir, repo_root=repo_root, python_version=args.python_version)
        dmg = make_dmg(built_app, dist_dir / "FireFlyCCW.dmg")
    except (RuntimeError, FileNotFoundError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(f"Built app bundle: {built_app}")
    print(f"Built disk image: {dmg} ({dmg.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
