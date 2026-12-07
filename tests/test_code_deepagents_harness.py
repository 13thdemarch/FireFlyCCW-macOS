from pathlib import Path
from unittest.mock import Mock

from deepagents import FilesystemPermission
from deepagents.backends import FilesystemBackend
from deepagents.middleware.filesystem import FilesystemMiddleware

from fireflyccw.coding.harness import (
    CODE_FILESYSTEM_TOOLS,
    SENSITIVE_WRITE_PATTERNS,
    build_code_filesystem_middleware,
    build_code_permissions,
    build_code_subagents,
    discover_workspace_memory_sources,
    discover_workspace_skill_sources,
)


def test_permissions_and_filesystem_middleware():
    readonly = build_code_permissions(readonly=True)
    assert readonly[0].operations == ["write"]
    assert readonly[0].paths == ["/**"]
    assert readonly[0].mode == "deny"
    assert build_code_permissions(readonly=False, protect_sensitive=False) is None
    protected = build_code_permissions(readonly=False)
    assert protected[0].paths == SENSITIVE_WRITE_PATTERNS

    middleware = build_code_filesystem_middleware(
        FilesystemBackend(root_dir=Path.cwd(), virtual_mode=True)
    )
    assert isinstance(middleware, FilesystemMiddleware)
    assert [tool.name for tool in middleware.tools] == CODE_FILESYSTEM_TOOLS


def test_workspace_sources_skip_links_and_oversized_memory(tmp_path):
    (tmp_path / "AGENTS.md").write_text("rules", encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_bytes(b"x" * 131073)
    (tmp_path / ".firefly" / "skills" / "one").mkdir(parents=True)
    (tmp_path / ".firefly" / "skills" / "one" / "SKILL.md").write_text(
        "skill", encoding="utf-8"
    )
    (tmp_path / ".agents" / "skills").mkdir(parents=True)
    (tmp_path / ".agents" / "skills" / "SKILL.md").write_text(
        "skill", encoding="utf-8"
    )

    assert discover_workspace_memory_sources(tmp_path) == ["/AGENTS.md"]
    assert discover_workspace_skill_sources(tmp_path) == [
        "/.firefly/skills/",
        "/.agents/skills/",
    ]


def test_build_code_subagents_uses_readonly_tools_and_shell_gate():
    summarization = Mock()
    repo = [Mock(name="repo")]
    analysis = [Mock(name="analysis")]
    shell = [Mock(name="shell")]
    subagents = build_code_subagents(
        files=Path("."),
        readonly=False,
        enable_shell=True,
        summarization=summarization,
        on_usage=None,
        skills=["/skills/coding/"],
        repo_tools=repo,
        analysis_tools_readonly=analysis,
        shell_tools=shell,
    )
    assert [agent["name"] for agent in subagents] == [
        "explorer",
        "reviewer",
        "verifier",
        "general-purpose",
    ]
    assert subagents[0]["tools"] == repo + analysis
    assert subagents[2]["tools"] == repo + analysis + shell
    assert subagents[0]["permissions"][0].paths == ["/**"]
    assert subagents[2]["permissions"][0].paths == ["/**"]
    assert all(agent["middleware"] == [summarization] for agent in subagents)
    assert subagents[3]["skills"] == ["/skills/coding/"]


def test_open_agent_code_compiles_with_all_upstream_features(tmp_path):
    from fireflyccw.runtime import open_agent
    from fireflyccw.smoke import OfflineModel

    workspace = tmp_path / "repo"
    workspace.mkdir()
    (workspace / "AGENTS.md").write_text("# Project Rules\nUse pytest.\n", encoding="utf-8")
    (workspace / ".firefly" / "skills" / "demo").mkdir(parents=True)
    (workspace / ".firefly" / "skills" / "demo" / "SKILL.md").write_text(
        "---\nname: demo\ndescription: demo skill\n---\n# Demo\n",
        encoding="utf-8",
    )

    with open_agent(
        "code",
        project="demo-proj",
        session="s1",
        model=OfflineModel(),
        data_root=tmp_path / "data",
        workspace_dir=workspace,
        code_subagents_enabled=True,
        code_protect_sensitive_files=True,
        code_load_agents_md=True,
        code_discover_workspace_skills=True,
        code_rubric_enabled=True,
    ) as (agent, config):
        assert agent is not None
        assert "configurable" in config
        tools_node = agent.nodes["tools"]
        tool_names = set(tools_node.bound.tools_by_name.keys())
        assert "code_search" in tool_names
        assert "grep" not in tool_names
        assert "execute" not in tool_names
        assert {"ls", "read_file", "write_file", "edit_file", "delete", "glob", "task", "write_todos"} <= tool_names
