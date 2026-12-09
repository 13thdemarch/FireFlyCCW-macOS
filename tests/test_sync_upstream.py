"""Tests for ``scripts/sync_upstream.py`` using a fake git runner.

The fake records the git commands the script would run and lets each test pick
the merge result, the conflict set and whether the tag is already merged. No
test touches the real repository or the network.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from scripts import sync_upstream as sync


PYPROJECT = """\
[build-system]
requires = ["hatchling"]

[project]
name = "fireflyccw"
version = "0.3.0"
description = "test"

[tool.hatch.build.targets.wheel]
packages = ["src/fireflyccw"]
"""

UV_LOCK = """\
version = 1

[[package]]
name = "fireflyccw"
version = "0.3.0"
source = { editable = "." }
"""


class FakeGit:
    def __init__(
        self,
        *,
        dirty: bool = False,
        upstream_url: str | None = "https://github.com/whereareme/FireFlyCCW.git",
        remote_commit: str | None = "abc123",
        already_merged: bool = False,
        branch_exists: bool = False,
        merge_ok: bool = True,
        conflicts: tuple[str, ...] = (),
    ) -> None:
        self.dirty = dirty
        self.upstream_url = upstream_url
        self.remote_commit = remote_commit
        self.already_merged = already_merged
        self._branch_exists = branch_exists
        self.merge_ok = merge_ok
        self.conflicts = list(conflicts)
        self.calls: list[tuple[str, ...]] = []

    def status_porcelain(self) -> str:
        return " M src/fireflyccw/updater.py" if self.dirty else ""

    def remote_url(self, name: str) -> str | None:
        self.calls.append(("remote", name))
        return self.upstream_url

    def fetch_upstream(self) -> None:
        self.calls.append(("fetch",))

    def resolve_commit(self, ref: str) -> str | None:
        self.calls.append(("resolve", ref))
        return self.remote_commit

    def is_ancestor(self, ref: str, branch: str) -> bool:
        self.calls.append(("is_ancestor", ref, branch))
        return self.already_merged

    def branch_exists(self, name: str) -> bool:
        return self._branch_exists

    def create_branch(self, name: str, start: str) -> None:
        self.calls.append(("create_branch", name, start))

    def merge_no_ff(self, ref: str) -> sync.CommandResult:
        self.calls.append(("merge", ref))
        if self.merge_ok:
            return sync.CommandResult(0)
        return sync.CommandResult(1, "", f"CONFLICT while merging {ref}")

    def conflicted_paths(self) -> list[str]:
        return list(self.conflicts)

    def show_file(self, ref: str, path: str) -> str | None:
        return None


class FakeCommands:
    def __init__(self, *, fail: set[str] | None = None) -> None:
        self.fail = fail or set()
        self.calls: list[tuple[list[str], Path, dict[str, str] | None]] = []

    def __call__(self, command, cwd, env):
        command = list(command)
        self.calls.append((command, cwd, dict(env) if env else None))
        label = " ".join(command)
        if label in self.fail:
            return sync.CommandResult(1, "failed output", "failed error")
        if "pytest" in label:
            return sync.CommandResult(0, "964 passed in 12.3s", "")
        return sync.CommandResult(0, "ok", "")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (tmp_path / "uv.lock").write_text(UV_LOCK, encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("upstream", "expected"),
    [
        ("0.2.0", "0.2.0.post1"),
        ("v0.2.0", "0.2.0.post1"),
        ("0.2.0.post1", "0.2.0.post2"),
        ("v0.2.0.post9", "0.2.0.post10"),
    ],
)
def test_next_fork_version_bumps_the_post_release(upstream, expected):
    assert sync.next_fork_version(upstream) == expected


def test_next_fork_version_rejects_a_non_version():
    with pytest.raises(sync.SyncError):
        sync.next_fork_version("main")


def test_conflicts_are_grouped_by_layer():
    grouped = sync.group_conflicts(
        [
            "README.md",
            "src/fireflyccw/i18n/en-US.json",
            "packaging/macos/Info.plist",
            "src/fireflyccw/updater.py",
            "tests/test_macos_native.py",
            "scripts/build_macos_release.py",
            "src/fireflyccw/cli.py",
        ]
    )

    assert list(grouped) == list(sync.CONFLICT_GROUP_ORDER)
    assert grouped["updater.py known conflict (re-apply tr() and fork feed constants)"] == [
        "src/fireflyccw/updater.py"
    ]
    assert grouped["macOS port"] == [
        "packaging/macos/Info.plist",
        "scripts/build_macos_release.py",
        "tests/test_macos_native.py",
    ]
    assert grouped["i18n catalogue"] == ["src/fireflyccw/i18n/en-US.json"]
    assert grouped["everything else"] == ["README.md", "src/fireflyccw/cli.py"]


def test_conflict_stops_with_exit_code_2_and_never_resolves(repo, capsys):
    git = FakeGit(
        merge_ok=False,
        conflicts=(
            "src/fireflyccw/updater.py",
            "packaging/macos/Info.plist",
            "src/fireflyccw/i18n/en-US.json",
            "src/fireflyccw/cli.py",
        ),
    )
    commands = FakeCommands()

    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=git,
        command_runner=commands,
        out=io.StringIO(),
        err=io.StringIO(),
    )

    assert status == 2
    assert commands.calls == []
    assert git.calls[-1] == ("merge", "v0.3.0")
    # The tree was not bumped and no gate ran: the script leaves the merge
    # in progress for a human to resolve.
    assert (repo / "pyproject.toml").read_text(encoding="utf-8") == PYPROJECT


def test_conflict_report_groups_paths(repo):
    git = FakeGit(
        merge_ok=False,
        conflicts=(
            "src/fireflyccw/updater.py",
            "packaging/macos/Info.plist",
            "src/fireflyccw/i18n/en-US.json",
            "src/fireflyccw/cli.py",
        ),
    )
    out = io.StringIO()
    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=git,
        command_runner=FakeCommands(),
        out=out,
        err=io.StringIO(),
    )

    assert status == 2
    text = out.getvalue()
    assert "nothing was auto-resolved" in text
    assert "updater.py known conflict" in text
    assert "macOS port" in text
    assert "i18n catalogue" in text
    assert "everything else" in text
    assert "git merge --abort" in text


def test_dirty_tree_is_refused_before_fetch_or_merge(repo):
    git = FakeGit(dirty=True)
    err = io.StringIO()

    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=git,
        command_runner=FakeCommands(),
        out=io.StringIO(),
        err=err,
    )

    assert status == 1
    assert "working tree is not clean" in err.getvalue()
    assert git.calls == []
    assert (repo / "pyproject.toml").read_text(encoding="utf-8") == PYPROJECT


def test_missing_upstream_remote_is_refused(repo):
    git = FakeGit(upstream_url=None)
    err = io.StringIO()

    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=git,
        command_runner=FakeCommands(),
        out=io.StringIO(),
        err=err,
    )

    assert status == 1
    assert "no 'upstream' remote" in err.getvalue()
    assert not any(call[0] == "fetch" for call in git.calls)


def test_dry_run_on_an_already_merged_tag_reports_nothing_to_do(repo):
    git = FakeGit(already_merged=True)
    out = io.StringIO()

    status = sync.sync_upstream(
        "v0.2.0",
        repo_root=repo,
        git=git,
        dry_run=True,
        command_runner=FakeCommands(),
        out=out,
        err=io.StringIO(),
    )

    assert status == 0
    assert "already merged into main; nothing to do" in out.getvalue()
    assert not any(call[0] in {"fetch", "create_branch", "merge"} for call in git.calls)


def test_dry_run_prints_the_plan_without_writing(repo):
    git = FakeGit(remote_commit=None)
    out = io.StringIO()

    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=git,
        dry_run=True,
        command_runner=FakeCommands(),
        out=out,
        err=io.StringIO(),
    )

    assert status == 0
    text = out.getvalue()
    assert "Sync plan for v0.3.0" in text
    assert "sync/v0.3.0" in text
    assert "0.3.0 -> 0.3.0.post1" in text
    assert "python -m pytest -q" in text
    assert "Next steps:" in text
    assert (repo / "pyproject.toml").read_text(encoding="utf-8") == PYPROJECT
    assert not any(call[0] in {"fetch", "create_branch", "merge"} for call in git.calls)


def test_clean_run_bumps_versions_and_runs_every_gate(repo):
    git = FakeGit()
    commands = FakeCommands()
    out = io.StringIO()

    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=git,
        command_runner=commands,
        out=out,
        err=io.StringIO(),
    )

    assert status == 0
    assert 'version = "0.3.0.post1"' in (repo / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.3.0.post1"' in (repo / "uv.lock").read_text(encoding="utf-8")
    assert ("fetch",) in git.calls
    assert ("create_branch", "sync/v0.3.0", "main") in git.calls
    assert ("merge", "v0.3.0") in git.calls
    labels = [" ".join(call[0]) for call in commands.calls]
    assert any("check_i18n.py" in label for label in labels)
    assert any("check_package.py --source-root ." in label for label in labels)
    assert any("tests/i18n_switch_check.cjs" in label for label in labels)
    assert any("tests/i18n_web_check.cjs" in label for label in labels)
    pytest_call = next(call for call in commands.calls if "pytest" in " ".join(call[0]))
    assert pytest_call[2]["QT_QPA_PLATFORM"] == "offscreen"
    assert "0.3.0.post1" in out.getvalue()
    assert "Next steps:" in out.getvalue()
    assert "git tag v0.3.0.post1" in out.getvalue()


def test_no_tests_skips_the_node_harnesses_and_pytest(repo):
    commands = FakeCommands()

    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=FakeGit(),
        no_tests=True,
        command_runner=commands,
        out=io.StringIO(),
        err=io.StringIO(),
    )

    assert status == 0
    labels = [" ".join(call[0]) for call in commands.calls]
    assert not any("pytest" in label for label in labels)
    assert not any("i18n_switch_check" in label for label in labels)
    assert any("check_i18n.py" in label for label in labels)


def test_new_pytest_failure_is_reported_against_the_baseline(repo, monkeypatch):
    baseline_dir = repo / ".superpowers" / "sdd" / "sync"
    baseline_dir.mkdir(parents=True)
    (baseline_dir / "baseline.txt").write_text(
        "FAILED tests/test_old.py::test_known\n", encoding="utf-8"
    )

    class FailingCommands(FakeCommands):
        def __call__(self, command, cwd, env):
            result = super().__call__(command, cwd, env)
            if "pytest" in " ".join(command):
                return sync.CommandResult(
                    1,
                    "1 failed, 10 passed in 1s\n"
                    "FAILED tests/test_old.py::test_known - AssertionError\n"
                    "FAILED tests/test_new.py::test_regression - AssertionError\n",
                    "",
                )
            return result

    out = io.StringIO()
    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=FakeGit(),
        command_runner=FailingCommands(),
        out=out,
        err=io.StringIO(),
    )

    assert status == 1
    text = out.getvalue()
    assert "NEW FAIL tests/test_new.py::test_regression" in text
    assert "NEW FAIL tests/test_old.py::test_known" not in text


def test_known_baseline_failure_does_not_block_the_sync(repo):
    baseline_dir = repo / ".superpowers" / "sdd" / "sync"
    baseline_dir.mkdir(parents=True)
    (baseline_dir / "baseline.txt").write_text(
        "FAILED tests/test_old.py::test_known\n", encoding="utf-8"
    )

    class KnownFailureCommands(FakeCommands):
        def __call__(self, command, cwd, env):
            result = super().__call__(command, cwd, env)
            if "pytest" in " ".join(command):
                return sync.CommandResult(
                    1,
                    "1 failed, 10 passed in 1s\n"
                    "FAILED tests/test_old.py::test_known - AssertionError\n",
                    "",
                )
            return result

    out = io.StringIO()
    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=FakeGit(),
        command_runner=KnownFailureCommands(),
        out=out,
        err=io.StringIO(),
    )

    assert status == 0
    assert "known failure(s) match baseline" in out.getvalue()


def test_broken_gate_stops_before_pytest(repo):
    commands = FakeCommands(fail={f"{sync.sys.executable} scripts/check_i18n.py"})
    out = io.StringIO()

    status = sync.sync_upstream(
        "v0.3.0",
        repo_root=repo,
        git=FakeGit(),
        command_runner=commands,
        out=out,
        err=io.StringIO(),
    )

    assert status == 1
    assert "[fail] i18n checker" in out.getvalue()
    assert not any("pytest" in " ".join(call[0]) for call in commands.calls)


def test_version_bump_leaves_other_toml_sections_alone(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        PYPROJECT.replace('version = "0.3.0"', 'version = "0.3.0"\n[tool.other]\nversion = "9.9.9"', 1),
        encoding="utf-8",
    )
    (tmp_path / "uv.lock").write_text(UV_LOCK, encoding="utf-8")

    sync.bump_versions(tmp_path, "0.3.0.post1")

    text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.3.0.post1"' in text
    assert 'version = "9.9.9"' in text


def test_fetch_upstream_retries_when_upstream_moved_a_tag(tmp_path):
    commands: list[list[str]] = []

    def runner(command, cwd, env):
        commands.append(list(command))
        if command[1:] == ["fetch", "upstream", "--tags"]:
            return sync.CommandResult(
                1, "", "! [rejected] v0.2.0 -> v0.2.0 (would clobber existing tag)"
            )
        return sync.CommandResult(0)

    sync.Git(tmp_path, runner=runner).fetch_upstream()

    assert commands[0] == ["git", "fetch", "upstream", "--tags"]
    assert commands[1] == [
        "git", "fetch", "--force", "upstream",
        "+refs/tags/*:refs/tags/*", "+refs/heads/*:refs/remotes/upstream/*",
    ]


def test_fetch_upstream_surfaces_unrelated_failures(tmp_path):
    def runner(command, cwd, env):
        return sync.CommandResult(128, "", "Could not resolve host: github.com")

    with pytest.raises(sync.SyncError, match="Could not resolve host"):
        sync.Git(tmp_path, runner=runner).fetch_upstream()
