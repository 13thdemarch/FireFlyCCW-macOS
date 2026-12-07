"""Integration tests verifying all upgraded code/chat/writing tools and UI labels."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fireflyccw.runtime import PROMPTS, open_agent
from fireflyccw.search_settings import SearchSettings
from fireflyccw.thinking import tool_step
from tests.test_thinking_window import OfflineModel


class CodeFullIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="firefly-code-int-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.workspace = self.root / "repo"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.settings = SearchSettings(path=self.root / "search-settings.json", environ={})

    def test_code_implement_binds_full_upgraded_toolset(self):
        model = OfflineModel()
        with open_agent(
            "code",
            project="full-repo",
            session="s1",
            data_root=self.root,
            workspace_dir=self.workspace,
            model=model,
            search_settings=self.settings,
            image_settings_provider=lambda: None,
            enable_web_search=True,
            code_mode="implement",
        ) as (agent, config):
            agent.invoke({"messages": [{"role": "user", "content": "hi"}]}, config)
            expected = {
                "repo_overview", "code_search", "git_status", "git_diff", "git_log",
                "code_outline", "find_symbols", "code_diagnostics", "git_show", "git_blame",
                "move_file", "copy_file",
                "run_command", "start_background_command", "check_background_command",
                "stop_background_command", "list_background_commands",
                "web_search", "fetch_web_page", "download_web_file",
                "search_web_images", "fetch_web_image", "show_workspace_image",
                "generate_image",
            }
            self.assertTrue(expected <= model.bound_tools, expected - model.bound_tools)

    def test_code_plan_readonly_hides_mutating_and_shell_tools(self):
        model = OfflineModel()
        with open_agent(
            "code",
            project="plan-repo",
            session="s2",
            data_root=self.root,
            workspace_dir=self.workspace,
            model=model,
            search_settings=self.settings,
            image_settings_provider=lambda: None,
            enable_web_search=True,
            code_mode="plan",
        ) as (agent, config):
            agent.invoke({"messages": [{"role": "user", "content": "hi"}]}, config)
            self.assertTrue({
                "code_outline", "find_symbols", "code_diagnostics",
                "git_show", "git_blame", "fetch_web_page",
                "search_web_images", "fetch_web_image", "show_workspace_image",
            } <= model.bound_tools)
            self.assertTrue({
                "move_file", "copy_file", "run_command", "start_background_command",
                "generate_image",
            }.isdisjoint(model.bound_tools))

    def test_code_offline_omits_all_web_tools(self):
        model = OfflineModel()
        with open_agent(
            "code",
            project="offline-repo",
            session="s3",
            data_root=self.root,
            workspace_dir=self.workspace,
            model=model,
            search_settings=self.settings,
            enable_web_search=False,
        ) as (agent, config):
            agent.invoke({"messages": [{"role": "user", "content": "hi"}]}, config)
            self.assertTrue({
                "web_search", "fetch_web_page", "download_web_file",
                "search_web_images", "fetch_web_image",
            }.isdisjoint(model.bound_tools))
            self.assertTrue({"code_outline", "code_diagnostics", "show_workspace_image"} <= model.bound_tools)

    def test_chat_and_writing_receive_web_fetch_tools(self):
        chat_model = OfflineModel()
        with open_agent("chat", session="c1", data_root=self.root,
                        model=chat_model, search_settings=self.settings) as (agent, config):
            agent.invoke({"messages": [{"role": "user", "content": "hi"}]}, config)
            self.assertIn("fetch_web_page", chat_model.bound_tools)
            self.assertNotIn("download_web_file", chat_model.bound_tools)

        writing_model = OfflineModel()
        with open_agent("writing", project="w1", session="s4", data_root=self.root,
                        workspace_dir=self.workspace, model=writing_model,
                        search_settings=self.settings) as (agent, config):
            agent.invoke({"messages": [{"role": "user", "content": "hi"}]}, config)
            self.assertTrue({"fetch_web_page", "download_web_file"} <= writing_model.bound_tools)

    def test_thinking_labels_cover_all_new_tools(self):
        cases = [
            ("fetch_web_page", {"url": "https://docs.python.org/3/"}, "读取网页正文", "[链接已隐藏]"),
            ("download_web_file", {"url": "https://example.com/a.json", "save_path": "data/a.json"}, "下载网络文件", "data/a.json"),
            ("code_outline", {"path": "src/app.py"}, "查看代码大纲", "src/app.py"),
            ("find_symbols", {"query": "open_agent"}, "查找符号定义", "open_agent"),
            ("code_diagnostics", {"path": "src"}, "代码语法体检", "src"),
            ("move_file", {"source": "a.py", "destination": "b.py"}, "移动文件", "a.py → b.py"),
            ("copy_file", {"source": "a.py", "destination": "c.py"}, "复制文件", "a.py → c.py"),
            ("git_show", {"ref": "HEAD", "path": "a.py"}, "查看提交详情", "HEAD · a.py"),
            ("git_blame", {"path": "a.py"}, "查看代码归属", "a.py"),
            ("start_background_command", {"command": "python -m http.server"}, "启动后台命令", "python -m http.server"),
            ("check_background_command", {"task_id": "abc123"}, "查看后台输出", "abc123"),
            ("stop_background_command", {"task_id": "abc123"}, "停止后台命令", "abc123"),
            ("list_background_commands", {}, "查看后台任务", ""),
        ]
        for name, args, expected_label, expected_detail in cases:
            step = tool_step({"id": name, "name": name, "args": args})
            self.assertEqual(step["label"], expected_label, name)
            self.assertEqual(step["detail"], expected_detail, name)

        for keyword in ("fetch_web_page", "download_web_file", "code_outline", "code_diagnostics", "start_background_command"):
            self.assertIn(keyword, PROMPTS["code"])


if __name__ == "__main__":
    unittest.main()
