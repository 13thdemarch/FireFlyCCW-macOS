"""Check that source and built artifacts contain the runtime assets."""

from __future__ import annotations

import argparse
import re
import sys
import tarfile
import zipfile
from pathlib import Path


REQUIRED_FILES = (
    "fireflyccw/conversation/web/index.html",
    "fireflyccw/live2d/web/renderer.js",
    "fireflyccw/live2d/ATTRIBUTION.md",
    "fireflyccw/live2d/UPSTREAM-LICENSE",
    "fireflyccw/character/firefly/prompt.md",
    "fireflyccw/i18n/en-US.json",
)
REQUIRED_PREFIXES = (
    "fireflyccw/live2d/assets/",
    "fireflyccw/coding/skills/",
    "fireflyccw/writing/academic/",
)
FORBIDDEN_PATH_PATTERNS = (
    re.compile(r"[A-Za-z]:\\Users\\[^\\\s`'\"]+\\"),
)


def check_source(root: Path) -> list[str]:
    errors = []
    for relative in REQUIRED_FILES:
        if not (root / "src" / relative).is_file():
            errors.append(f"missing source file: src/{relative}")
    for relative in REQUIRED_PREFIXES:
        if not any((root / "src" / relative).glob("**/*")):
            errors.append(f"missing source directory: src/{relative}")
    for relative in ("README.md", "README-CN.md", "docs/DEPLOYMENT.md"):
        path = root / relative
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            for pattern in FORBIDDEN_PATH_PATTERNS:
                match = pattern.search(text)
                if match is not None:
                    errors.append(f"local path remains in {relative}: {match.group(0)}")
    return errors


def archive_names(path: Path) -> set[str]:
    if path.suffix == ".whl":
        with zipfile.ZipFile(path) as archive:
            return {name.rstrip("/") for name in archive.namelist()}
    if path.name.endswith((".tar.gz", ".tar.bz2", ".tar.xz", ".tgz")):
        with tarfile.open(path) as archive:
            return {member.name.rstrip("/") for member in archive.getmembers()}
    raise ValueError(f"unsupported archive: {path}")


def check_archive(path: Path) -> list[str]:
    names = archive_names(path)
    errors = []
    for relative in REQUIRED_FILES:
        if not any(name == relative or name.endswith(f"/{relative}") for name in names):
            errors.append(f"{path.name}: missing {relative}")
    for relative in REQUIRED_PREFIXES:
        if not any(
            name.startswith(relative) or f"/{relative}" in name
            for name in names
        ):
            errors.append(f"{path.name}: missing {relative}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path, default=Path("."))
    parser.add_argument("--archive", type=Path, action="append", default=[])
    args = parser.parse_args()

    errors = check_source(args.source_root.resolve())
    for archive in args.archive:
        if archive.suffix == ".whl" or archive.name.endswith(
            (".tar.gz", ".tar.bz2", ".tar.xz", ".tgz")
        ):
            errors.extend(check_archive(archive.resolve()))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("package checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
