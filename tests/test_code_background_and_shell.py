"""Track 3 coverage for background shell execution and environment policy."""

import shutil
import time
from pathlib import Path
from typing import TypedDict

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from fireflyccw.coding.background import (
    BackgroundProcessManager,
    background_shell_tools,
)
from fireflyccw.coding.permissions import SessionPermissionState, classify_command_risk
from fireflyccw.coding.shell import redact_sensitive_text, sanitize_env


def py_command(code: str, *, unbuffered: bool = True) -> str:
    executable = shutil.which("python") or "python"
    flag = " -u" if unbuffered else ""
    return f'{executable}{flag} -c "{code}"'


def wait_for(predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.05)
    assert predicate()


def test_sanitize_env_keeps_proxy_registries_and_redacts_credentials():
    values = {
        "HTTP_PROXY": "http://user:pass@proxy.local:8080",
        "http_proxy": "http://lower:secret@proxy.local:8080",
        "HTTPS_PROXY": "https://proxy.local:8443",
        "ALL_PROXY": "socks5://proxy.local:1080",
        "no_proxy": "localhost,127.0.0.1",
        "UV_INDEX_URL": "https://pypi.example/simple",
        "UV_DEFAULT_INDEX": "https://pypi.example/simple",
        "PIP_INDEX_URL": "https://pypi.example/simple",
        "PIP_EXTRA_INDEX_URL": "https://extra.example/simple",
        "NPM_CONFIG_REGISTRY": "https://npm.example",
        "GOPROXY": "https://go.example",
        "NODE_OPTIONS": "--max-old-space-size=2048",
        "CARGO_NET_GIT_FETCH_WITH_CLI": "true",
        "OPENAI_API_KEY": "secret",
        "MY_TOKEN": "secret",
        "FIREFLY_SECRET": "secret",
        "GITHUB_TOKEN": "secret",
        "UNLISTED_VAR": "secret",
    }
    clean = sanitize_env(values)
    assert all(name in clean for name in values if name not in {
        "OPENAI_API_KEY", "MY_TOKEN", "FIREFLY_SECRET", "GITHUB_TOKEN", "UNLISTED_VAR",
    })
    assert all(name not in clean for name in (
        "OPENAI_API_KEY", "MY_TOKEN", "FIREFLY_SECRET", "GITHUB_TOKEN", "UNLISTED_VAR",
    ))
    redacted = redact_sensitive_text(values["HTTP_PROXY"])
    assert "user:pass@" not in redacted
    assert "http://[REDACTED]@proxy.local:8080" in redacted


def test_expanded_low_risk_commands_preserve_guards():
    low = (
        "Get-ChildItem", "dir", "ls", "git show", "git branch", "git branch -a",
        "git rev-parse", "python -m py_compile a.py", "python -m unittest",
        "uv pip list", "pip list", "pip3 list", "npm list", "cargo check", "cargo test",
        "go test ./...", "go vet ./...", "eslint .", "vitest run", "jest", "flake8",
        "black --check .", "ruff format --check", "node --check app.js",
        "where python", "which python",
    )
    assert all(classify_command_risk(command)["level"] == "low" for command in low)
    assert classify_command_risk("git branch -D feat")["level"] != "low"
    for command in (
        "Get-ChildItem env:", "dir env:", "ls env:", "echo x `whoami`",
        "git reset --hard", "iex 1", "rm -rf /", "ls | cat", "dir; echo 1",
        "git show HEAD > out.txt",
    ):
        risk = classify_command_risk(command)
        assert risk["level"] != "low" or risk["blocked"], command
    assert classify_command_risk("rm -rf /")["blocked"]


def test_background_process_lifecycle_and_output(tmp_path):
    manager = BackgroundProcessManager()
    try:
        command = py_command("import time; print('line-1', flush=True); time.sleep(30)")
        started = manager.start(command, workspace_root=tmp_path, startup_wait=0.2)
        assert started["status"] == "running"
        wait_for(lambda: "line-1" in manager.check(started["task_id"])["output"])
        assert any(item["task_id"] == started["task_id"] for item in manager.list_tasks())
        stopped = manager.stop(started["task_id"])
        assert stopped["status"] == "stopped"
        assert manager.stop(started["task_id"])["status"] == "stopped"

        completed = manager.start(py_command("print('done')"), workspace_root=tmp_path, startup_wait=1.5)
        failed = manager.start(py_command("raise SystemExit(7)"), workspace_root=tmp_path, startup_wait=1.5)
        assert completed["status"] == "completed" and completed["exit_code"] == 0
        assert failed["status"] == "failed" and failed["exit_code"] != 0
    finally:
        manager.shutdown_all()


def test_background_output_is_bounded_and_redacted(tmp_path):
    manager = BackgroundProcessManager(max_output_bytes=32)
    try:
        command = py_command(
            "print('A' * 100, flush=True); "
            "print('http://user:pass@proxy.local:8080', flush=True)"
        )
        result = manager.start(command, workspace_root=tmp_path, startup_wait=1.5)
        result = manager.check(result["task_id"], tail_chars=8000)
        assert result["status"] == "completed"
        assert result["truncated"]
        assert len(result["output"].encode()) <= 32
        assert "user:pass@" not in result["output"]
    finally:
        manager.shutdown_all()


def test_background_concurrency_limit_and_shutdown(tmp_path):
    manager = BackgroundProcessManager(max_tasks=2)
    try:
        command = py_command("import time; time.sleep(30)")
        first = manager.start(command, workspace_root=tmp_path, startup_wait=0.1)
        second = manager.start(command, workspace_root=tmp_path, startup_wait=0.1)
        with pytest.raises(ValueError):
            manager.start(command, workspace_root=tmp_path, startup_wait=0.1)
        manager.stop(first["task_id"])
        replacement = manager.start(command, workspace_root=tmp_path, startup_wait=0.1)
        manager.shutdown_all()
        manager.shutdown_all()
        assert all(item["status"] == "stopped" for item in manager.list_tasks())
        assert replacement["task_id"] != first["task_id"]
        assert second["task_id"] != replacement["task_id"]
    finally:
        manager.shutdown_all()


def test_background_rejects_blocked_commands_and_invalid_cwd(tmp_path):
    manager = BackgroundProcessManager()
    try:
        with pytest.raises(ValueError):
            manager.start("rm -rf /", workspace_root=tmp_path)
        with pytest.raises(ValueError):
            manager.start("echo no", workspace_root=tmp_path, cwd="..")
        with pytest.raises(KeyError):
            manager.check("missing")
        with pytest.raises(KeyError):
            manager.stop("missing")
    finally:
        manager.shutdown_all()


class State(TypedDict, total=False):
    result: str


def invoke_with_review(tool, command, resume):
    def node(state):
        return {"result": tool.invoke({"command": command})}

    graph_builder = StateGraph(State)
    graph_builder.add_node("run", node)
    graph_builder.add_edge(START, "run")
    graph_builder.add_edge("run", END)
    graph = graph_builder.compile(checkpointer=MemorySaver())
    config = {"configurable": {"thread_id": "background-test"}}
    first = graph.invoke({}, config)
    assert first["__interrupt__"][0].value["kind"] == "command_approval"
    return graph.invoke(Command(resume=resume), config)


def test_background_shell_tools_names_and_approval_flow(tmp_path):
    manager = BackgroundProcessManager()
    events = []
    state = SessionPermissionState("request_review")
    tools = background_shell_tools(
        tmp_path, permission_state=state, manager=manager, on_command_event=events.append
    )
    assert [item.name for item in tools] == [
        "start_background_command",
        "check_background_command",
        "stop_background_command",
        "list_background_commands",
    ]
    start, check, stop, listing = tools
    command = py_command("import time; print('approved', flush=True); time.sleep(30)")
    try:
        denied = invoke_with_review(start, command, {"action": "deny", "note": "nope"})
        assert "命令已拒绝" in denied["result"]
        assert any(event["status"] == "pending_approval" for event in events)
        assert manager.list_tasks() == []

        allowed = invoke_with_review(start, command, {"action": "allow_once"})
        task_id = manager.list_tasks()[0]["task_id"]
        assert task_id in allowed["result"]
        assert "approved" in check.invoke({"task_id": task_id}) or "状态：" in check.invoke(
            {"task_id": task_id}
        )
        assert task_id in listing.invoke({})
        assert "stopped" in stop.invoke({"task_id": task_id})

        prefix_state = SessionPermissionState("request_review")
        prefix_tools = background_shell_tools(
            tmp_path, permission_state=prefix_state, manager=manager, on_command_event=events.append
        )
        prefix_result = invoke_with_review(prefix_tools[0], "python --version", {
            "action": "allow_prefix", "prefix": "python",
        })
        assert "任务：" in prefix_result["result"]
        before = len([event for event in events if event["status"] == "pending_approval"])
        prefix_tools[0].invoke({"command": "python --version"})
        after = len([event for event in events if event["status"] == "pending_approval"])
        assert after == before
    finally:
        manager.shutdown_all()


def test_background_shell_tools_turbo_still_reviews_high_risk(tmp_path):
    manager = BackgroundProcessManager()
    events = []
    tools = background_shell_tools(
        tmp_path,
        permission_state=SessionPermissionState("turbo"),
        manager=manager,
        on_command_event=events.append,
    )
    try:
        result = tools[0].invoke({"command": "echo turbo"})
        assert "状态：" in result
        assert not any(event["status"] == "pending_approval" for event in events)
        reviewed = invoke_with_review(tools[0], "git reset --hard", {"action": "deny"})
        assert "命令已拒绝" in reviewed["result"]
        assert any(
            event["status"] == "pending_approval" and event["risk"]["level"] == "high"
            for event in events
        )
    finally:
        manager.shutdown_all()
