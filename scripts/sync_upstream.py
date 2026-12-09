#!/usr/bin/env python3
"""Merge an upstream FireFlyCCW tag into the fork and run the fork gates.

Usage::

    .venv/bin/python scripts/sync_upstream.py v0.3.0
    .venv/bin/python scripts/sync_upstream.py v0.3.0 --dry-run
    .venv/bin/python scripts/sync_upstream.py v0.3.0 --no-tests

The script never pushes and never resolves a conflict automatically. A clean
merge gets the fork post-release version, the i18n/package gates, both node
harnesses and the full pytest suite; pytest failures are compared with the
recorded ``.superpowers/sdd/*/baseline.txt`` so pre-existing failures do not
block a sync.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Sequence, TextIO

REPO_ROOT = Path(__file__).resolve().parents[1]

MAIN_BRANCH = "main"
UPSTREAM_REMOTE = "upstream"
SYNC_PREFIX = "sync/"

# Upstream files whose fork-specific changes are known to conflict. Re-apply
# the ``tr()`` wrappers and the FIREFLY_UPDATE_REPO feed constants on top of
# the upstream version; never let a merge pick one side wholesale.
KNOWN_CONFLICT_FILES = ("src/fireflyccw/updater.py",)

MACOS_PREFIXES = (
    "packaging/macos/",
    "src/fireflyccw/macos",
    "tests/test_macos",
    "tests/test_desktop_macos",
    "tests/test_build_macos_release",
)
MACOS_FILES = (
    "start-fireflyccw.command",
    "scripts/build_macos_release.py",
    "docs/TESTING-macos.md",
)

I18N_PREFIX = "src/fireflyccw/i18n/"

QT_TEST_ENV = {
    "QT_QPA_PLATFORM": "offscreen",
    "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu --no-sandbox",
}

_VERSION_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)(?:\.post(\d+))?$")
_PROJECT_VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"\s*$')
_LOCK_VERSION_RE = re.compile(r'^version\s*=\s*"([^"]+)"\s*$')
_FAILED_LINE_RE = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)")
_PYTEST_FAILED_COUNT_RE = re.compile(r"(\d+)\s+failed")
_PYTEST_PASSED_COUNT_RE = re.compile(r"(\d+)\s+passed")


class SyncError(RuntimeError):
    """A precondition or command failed in a way the caller must fix."""


@dataclass
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def output(self) -> str:
        return "\n".join(part for part in (self.stdout.strip(), self.stderr.strip()) if part)


CommandRunner = Callable[[Sequence[str], Path, Mapping[str, str] | None], CommandResult]


def default_command_runner(
    command: Sequence[str],
    cwd: Path,
    env: Mapping[str, str] | None = None,
) -> CommandResult:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    try:
        completed = subprocess.run(
            [str(part) for part in command],
            cwd=str(cwd),
            env=merged_env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )
    except FileNotFoundError as error:
        return CommandResult(127, "", str(error))
    return CommandResult(completed.returncode, completed.stdout, completed.stderr)


class Git:
    """Thin wrapper around the git commands this script needs."""

    def __init__(self, repo_root: Path, runner: CommandRunner = default_command_runner):
        self.repo_root = Path(repo_root)
        self.runner = runner

    def run(self, *args: str, check: bool = True) -> CommandResult:
        result = self.runner(["git", *args], self.repo_root, None)
        if check and result.returncode != 0:
            detail = result.output or "no output"
            raise SyncError(f"git {' '.join(args)} failed ({result.returncode}):\n{detail}")
        return result

    def status_porcelain(self) -> str:
        return self.run("status", "--porcelain").stdout.strip()

    def remote_url(self, name: str) -> str | None:
        result = self.run("remote", "get-url", name, check=False)
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    def fetch_upstream(self) -> None:
        """Fetch upstream branches and tags.

        Upstream sometimes moves a release tag (``v0.2.0`` was re-pointed at the
        post-release fix commit), and plain ``fetch --tags`` refuses to clobber
        the fork's stale copy of that tag, aborting every sync run. Retry once
        with an explicit tag refspec so the fork adopts upstream's current tag
        instead of failing forever on the same tag object.
        """
        result = self.run("fetch", UPSTREAM_REMOTE, "--tags", check=False)
        if result.returncode == 0:
            return
        detail = "\n".join(part for part in (result.stdout.strip(), result.stderr.strip()) if part)
        if "would clobber" not in detail:
            raise SyncError(f"git fetch {UPSTREAM_REMOTE} --tags failed ({result.returncode}):\n{detail}")
        self.run(
            "fetch", "--force", UPSTREAM_REMOTE,
            "+refs/tags/*:refs/tags/*", "+refs/heads/*:refs/remotes/upstream/*",
        )

    def resolve_commit(self, ref: str) -> str | None:
        result = self.run("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    def is_ancestor(self, ref: str, branch: str) -> bool:
        result = self.run("merge-base", "--is-ancestor", ref, branch, check=False)
        return result.returncode == 0

    def branch_exists(self, name: str) -> bool:
        result = self.run("rev-parse", "--verify", "--quiet", f"refs/heads/{name}", check=False)
        return result.returncode == 0

    def create_branch(self, name: str, start: str) -> None:
        self.run("switch", "-c", name, start)

    def merge_no_ff(self, ref: str) -> CommandResult:
        return self.run("merge", "--no-ff", ref, check=False)

    def conflicted_paths(self) -> list[str]:
        result = self.run("diff", "--name-only", "--diff-filter=U", check=False)
        return [line.strip() for line in result.stdout.splitlines() if line.strip()]

    def show_file(self, ref: str, path: str) -> str | None:
        result = self.run("show", f"{ref}:{path}", check=False)
        if result.returncode != 0:
            return None
        return result.stdout


# ---------------------------------------------------------------------------
# Version handling
# ---------------------------------------------------------------------------


def parse_upstream_version(ref: str) -> str | None:
    """Return the version encoded by a tag name, or None for a non-version ref."""
    match = _VERSION_RE.match(ref.strip())
    if match is None:
        return None
    base, post = match.groups()
    return f"{base}.post{post}" if post else base


def next_fork_version(upstream_version: str) -> str:
    """Map an upstream version to the fork's next post-release version.

    ``0.3.0`` -> ``0.3.0.post1`` and ``0.3.0.post1`` -> ``0.3.0.post2``.
    """
    value = upstream_version.strip()
    match = _VERSION_RE.match(value)
    if match is None:
        raise SyncError(
            f"cannot derive a fork post-release from {upstream_version!r}; "
            "expected a version tag such as v0.3.0 or v0.3.0.post1"
        )
    base, post = match.groups()
    return f"{base}.post{int(post) + 1}" if post else f"{base}.post1"


def _replace_project_version(text: str, new_version: str) -> tuple[str, str]:
    lines = text.splitlines(keepends=True)
    in_project = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped == "[project]":
            in_project = True
            continue
        if in_project and stripped.startswith("[") and stripped.endswith("]"):
            break
        if in_project:
            match = _PROJECT_VERSION_RE.match(line.strip())
            if match is not None:
                old_version = match.group(1)
                ending = "\n" if line.endswith("\n") else ""
                lines[index] = f'version = "{new_version}"{ending}'
                return "".join(lines), old_version
    raise SyncError("pyproject.toml has no [project] version line")


def _replace_lock_version(text: str, new_version: str) -> tuple[str, str]:
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if line.strip() != 'name = "fireflyccw"':
            continue
        for candidate in range(index + 1, min(index + 8, len(lines))):
            if lines[candidate].strip().startswith("[["):
                break
            match = _LOCK_VERSION_RE.match(lines[candidate].strip())
            if match is not None:
                old_version = match.group(1)
                ending = "\n" if lines[candidate].endswith("\n") else ""
                lines[candidate] = f'version = "{new_version}"{ending}'
                return "".join(lines), old_version
    raise SyncError('uv.lock has no fireflyccw package version line')


def bump_versions(repo_root: Path, new_version: str) -> tuple[str, str]:
    """Rewrite pyproject.toml and uv.lock and return their previous versions."""
    pyproject_path = Path(repo_root) / "pyproject.toml"
    lock_path = Path(repo_root) / "uv.lock"
    pyproject_text = pyproject_path.read_text(encoding="utf-8")
    lock_text = lock_path.read_text(encoding="utf-8")
    updated_pyproject, old_pyproject = _replace_project_version(pyproject_text, new_version)
    updated_lock, old_lock = _replace_lock_version(lock_text, new_version)
    pyproject_path.write_text(updated_pyproject, encoding="utf-8")
    lock_path.write_text(updated_lock, encoding="utf-8")
    return old_pyproject, old_lock


# ---------------------------------------------------------------------------
# Conflict reporting
# ---------------------------------------------------------------------------


def classify_conflict(path: str) -> str:
    if path in KNOWN_CONFLICT_FILES:
        return "updater.py known conflict (re-apply tr() and fork feed constants)"
    if path.startswith(MACOS_PREFIXES) or path in MACOS_FILES:
        return "macOS port"
    if path.startswith(I18N_PREFIX):
        return "i18n catalogue"
    return "everything else"


CONFLICT_GROUP_ORDER = (
    "updater.py known conflict (re-apply tr() and fork feed constants)",
    "macOS port",
    "i18n catalogue",
    "everything else",
)


def group_conflicts(paths: Iterable[str]) -> dict[str, list[str]]:
    grouped = {group: [] for group in CONFLICT_GROUP_ORDER}
    for path in sorted(paths):
        grouped[classify_conflict(path)].append(path)
    return {group: files for group, files in grouped.items() if files}


def print_conflict_report(paths: Iterable[str], out: TextIO, branch: str) -> None:
    grouped = group_conflicts(paths)
    total = sum(len(files) for files in grouped.values())
    print(f"Merge stopped on {total} conflicted path(s); nothing was auto-resolved.", file=out)
    for group, files in grouped.items():
        print(f"\n  {group}:", file=out)
        for path in files:
            print(f"    {path}", file=out)
    print(
        "\nResolve the conflicts on "
        f"{branch}, then:\n"
        "  git add <resolved paths> && git commit\n"
        "  .venv/bin/python scripts/sync_upstream.py --help   # then rerun the gates manually\n"
        "Abort with: git merge --abort",
        file=out,
    )


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def pytest_node_ids(output: str) -> set[str]:
    failures: set[str] = set()
    for line in output.splitlines():
        match = _FAILED_LINE_RE.match(line.strip())
        if match is not None:
            failures.add(match.group(1))
    return failures


def find_baseline(repo_root: Path) -> Path | None:
    candidates = sorted(
        (Path(repo_root) / ".superpowers" / "sdd").glob("*/baseline.txt"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None


def read_baseline(path: Path) -> set[str]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return set()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    failures = pytest_node_ids(text)
    for line in lines:
        if "::" in line and not line.startswith("#"):
            failures.add(line.split(" - ", 1)[0].strip())
    return failures


def _print_check_output(result: CommandResult, out: TextIO, err: TextIO) -> None:
    if result.stdout.strip():
        print(result.stdout.rstrip(), file=out)
    if result.stderr.strip():
        print(result.stderr.rstrip(), file=err)


def run_checks(
    repo_root: Path,
    *,
    no_tests: bool,
    command_runner: CommandRunner,
    out: TextIO,
    err: TextIO,
) -> int:
    python = sys.executable
    gates = [
        ("i18n checker", [python, "scripts/check_i18n.py"]),
        ("package checker", [python, "scripts/check_package.py", "--source-root", "."]),
    ]
    if not no_tests:
        gates.extend(
            [
                ("i18n switch harness", ["node", "tests/i18n_switch_check.cjs"]),
                ("i18n web harness", ["node", "tests/i18n_web_check.cjs"]),
            ]
        )

    for label, command in gates:
        print(f"[..] {label}", file=out)
        result = command_runner(command, repo_root, None)
        if result.returncode != 0:
            print(f"[fail] {label} (exit {result.returncode})", file=out)
            _print_check_output(result, out, err)
            return 1
        print(f"[ok] {label}", file=out)

    if no_tests:
        print("[skip] pytest suite (--no-tests)", file=out)
        return 0

    print("[..] pytest suite", file=out)
    result = command_runner([python, "-m", "pytest", "-q"], repo_root, QT_TEST_ENV)
    failures = pytest_node_ids(result.stdout + "\n" + result.stderr)
    baseline_path = find_baseline(repo_root)
    baseline = read_baseline(baseline_path) if baseline_path is not None else set()
    new_failures = sorted(failures - baseline)

    if new_failures:
        print(f"[fail] pytest: {len(new_failures)} new failing node-id(s)", file=out)
        for node_id in new_failures:
            print(f"  NEW FAIL {node_id}", file=out)
        if baseline_path is None:
            print("  (no .superpowers/sdd/*/baseline.txt was found)", file=out)
        _print_check_output(result, out, err)
        return 1

    if result.returncode != 0 and not failures:
        print(f"[fail] pytest crashed without a failing node-id (exit {result.returncode})", file=out)
        _print_check_output(result, out, err)
        return 1

    passed = _PYTEST_PASSED_COUNT_RE.search(result.stdout)
    failed = _PYTEST_FAILED_COUNT_RE.search(result.stdout)
    summary = []
    if passed is not None:
        summary.append(f"{passed.group(1)} passed")
    if failed is not None:
        summary.append(f"{failed.group(1)} failed")
    detail = f" ({', '.join(summary)})" if summary else ""
    if failures and baseline_path is not None:
        print(
            f"[ok] pytest: {len(failures)} known failure(s) match baseline {baseline_path}{detail}",
            file=out,
        )
    else:
        print(f"[ok] pytest: no new failures{detail}", file=out)
    return 0


# ---------------------------------------------------------------------------
# Main flow
# ---------------------------------------------------------------------------


def next_steps(tag: str, version: str, *, out: TextIO) -> None:
    branch = f"{SYNC_PREFIX}{tag}"
    print(
        "Next steps:\n"
        f"  1. Review the diff: git diff {MAIN_BRANCH}...{branch}\n"
        f"  2. Merge into {MAIN_BRANCH}: git switch {MAIN_BRANCH} && git merge --no-ff {branch}\n"
        "  3. Build: uv run --locked python scripts/build_macos_release.py --dist-dir dist\n"
        f"  4. Tag: git tag v{version}\n"
        "  5. Release: publish FireFlyCCW.dmg and latest.json on the fork release feed "
        "(the script never pushes).",
        file=out,
    )


def _plan(
    tag: str,
    *,
    git: Git,
    branch: str,
    upstream_version: str,
    target_version: str,
    no_tests: bool,
    out: TextIO,
) -> None:
    remote = git.remote_url(UPSTREAM_REMOTE) or "(missing)"
    exists = git.resolve_commit(tag) is not None
    print(f"Sync plan for {tag}", file=out)
    print(f"  upstream remote: {remote}", file=out)
    print(f"  working tree:    clean", file=out)
    print(f"  base branch:     {MAIN_BRANCH}", file=out)
    print(f"  sync branch:     {branch}", file=out)
    print(f"  merge:           git merge --no-ff {tag}", file=out)
    if exists:
        print(f"  upstream ref:    {tag} is available locally", file=out)
    else:
        print(f"  upstream ref:    {tag} is not local yet; a real run fetches it first", file=out)
    print(
        f"  version:         {upstream_version} -> {target_version} "
        "(pyproject.toml + uv.lock)",
        file=out,
    )
    print("  gates:", file=out)
    print("    - python scripts/check_i18n.py", file=out)
    print("    - python scripts/check_package.py --source-root .", file=out)
    if no_tests:
        print("    - pytest and node harnesses skipped (--no-tests)", file=out)
    else:
        print("    - node tests/i18n_switch_check.cjs", file=out)
        print("    - node tests/i18n_web_check.cjs", file=out)
        print("    - python -m pytest -q (Qt offscreen env)", file=out)
    print(file=out)
    next_steps(tag, target_version, out=out)


def sync_upstream(
    tag: str,
    *,
    repo_root: Path = REPO_ROOT,
    dry_run: bool = False,
    no_tests: bool = False,
    git: Git | None = None,
    command_runner: CommandRunner = default_command_runner,
    out: TextIO = sys.stdout,
    err: TextIO = sys.stderr,
) -> int:
    repo_root = Path(repo_root).resolve()
    git = git or Git(repo_root)
    branch = f"{SYNC_PREFIX}{tag}"

    if git.status_porcelain():
        print("error: the working tree is not clean; commit or stash changes first.", file=err)
        return 1

    remote = git.remote_url(UPSTREAM_REMOTE)
    if remote is None:
        print(f"error: no '{UPSTREAM_REMOTE}' remote; add one with:", file=err)
        print("  git remote add upstream https://github.com/whereareme/FireFlyCCW.git", file=err)
        return 1

    if not dry_run:
        print(f"[..] fetch {UPSTREAM_REMOTE} --tags", file=out)
        git.fetch_upstream()
        print("[ok] fetched upstream tags", file=out)

    if git.is_ancestor(tag, MAIN_BRANCH):
        print(f"{tag} is already merged into {MAIN_BRANCH}; nothing to do.", file=out)
        return 0

    upstream_version = parse_upstream_version(tag)
    if upstream_version is None:
        pyproject_text = git.show_file(tag, "pyproject.toml")
        if pyproject_text is None:
            print(f"error: cannot resolve {tag!r} or read its pyproject.toml.", file=err)
            return 1
        try:
            upstream_version = str(tomllib.loads(pyproject_text)["project"]["version"])
        except (KeyError, tomllib.TOMLDecodeError) as error:
            print(f"error: cannot read the upstream version from {tag}: {error}", file=err)
            return 1
    target_version = next_fork_version(upstream_version)

    if dry_run:
        _plan(
            tag,
            git=git,
            branch=branch,
            upstream_version=upstream_version,
            target_version=target_version,
            no_tests=no_tests,
            out=out,
        )
        return 0

    if git.resolve_commit(tag) is None:
        print(f"error: upstream ref {tag!r} does not exist after fetching.", file=err)
        return 1
    if git.branch_exists(branch):
        print(f"error: branch {branch} already exists; delete it or pick another sync.", file=err)
        return 1

    print(f"[..] create {branch} from {MAIN_BRANCH}", file=out)
    git.create_branch(branch, MAIN_BRANCH)
    print(f"[ok] created {branch}", file=out)

    print(f"[..] merge --no-ff {tag}", file=out)
    merge = git.merge_no_ff(tag)
    if merge.returncode != 0:
        conflicts = git.conflicted_paths()
        if conflicts:
            print_conflict_report(conflicts, out, branch)
            return 2
        print(f"[fail] merge failed without conflicts (exit {merge.returncode})", file=out)
        _print_check_output(merge, out, err)
        return 1
    print(f"[ok] merged {tag}", file=out)

    old_project, old_lock = bump_versions(repo_root, target_version)
    print(
        f"[ok] version {old_project} -> {target_version} "
        f"(uv.lock {old_lock} -> {target_version})",
        file=out,
    )

    status = run_checks(
        repo_root,
        no_tests=no_tests,
        command_runner=command_runner,
        out=out,
        err=err,
    )
    if status != 0:
        print(f"error: checks failed on {branch}; fix them before merging into {MAIN_BRANCH}.", file=err)
        return status

    print(file=out)
    next_steps(tag, target_version, out=out)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Merge an upstream FireFlyCCW tag into the fork and run the fork gates."
    )
    parser.add_argument("tag", help="upstream tag or ref to sync, e.g. v0.3.0")
    parser.add_argument("--dry-run", action="store_true", help="print the plan without changing anything")
    parser.add_argument("--no-tests", action="store_true", help="run only the i18n/package gates")
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="repository to operate on (default: the checkout containing this script)",
    )
    args = parser.parse_args(argv)

    try:
        return sync_upstream(
            args.tag,
            repo_root=args.repo_root,
            dry_run=args.dry_run,
            no_tests=args.no_tests,
        )
    except SyncError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
