"""Model failures and catalog refresh regressions; never use real user settings."""

import asyncio
import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication

from fireflyccw.api_profiles import ApiProfiles
from fireflyccw.conversation.window import ConversationWindow, RequestWorker
from fireflyccw.runtime import PROMPTS
from fireflyccw.settings import SettingsBridge, SettingsWorker, connection_error
from fireflyccw.smoke import OfflineModel


MODEL = "gemini-4-hydrogen-high"
LIVE_MODEL = "gemini-4-hydrogen-xhigh"
GENERIC_400 = (
    "接口拒绝请求（HTTP 400），请检查模型 ID、指令角色，"
    "以及当前模型或网关是否支持所发送的图片 / PDF。"
)


def model_error(status=400, body=None):
    error = RuntimeError("PRIVATE-PROMPT sk-private-key")
    error.status_code = status
    error.body = body if body is not None else {"error": {"message": "模型不存在或未启用"}}
    return error


def unavailable_message(status=400, mode="写作模式", model=MODEL):
    label = f"「{model}」" if model else ""
    return (
        f"{mode}所选模型{label}不存在或未启用（HTTP {status}）。"
        "请点击右下角模型选择器，刷新列表并切换可用模型。"
    )


class ConnectionErrorTests(unittest.TestCase):
    def test_graph_recursion_error_explains_tool_limit(self):
        from langgraph.errors import GraphRecursionError

        message = connection_error(GraphRecursionError("PRIVATE-PROMPT"), mode="writing")
        self.assertEqual(message, (
            "本轮任务执行的工具步骤达到上限，已自动中止。"
            "你可以让助手先总结目前查到的内容，或将问题拆小后继续。"
        ))
        self.assertNotIn("检查网络和接口配置", message)
        self.assertNotIn("PRIVATE-PROMPT", message)

    def test_model_unavailable_messages(self):
        cases = [
            (400, {"error": {"message": "模型不存在或未启用"}}),
            (400, {"error": {"code": "model_not_found"}}),
            (404, {"error": {"message": "unknown model id"}}),
            (400, {"type": "model_not_found"}),
            (400, {"message": "模型不可用"}),
            (404, {"error": {"message": "MODEL NOT FOUND"}}),
            (400, {"message": "model does not exist"}),
            (400, {"message": "model not enabled"}),
            (400, {"error": {"type": "invalid model"}}),
        ]
        for status, body in cases:
            with self.subTest(status=status, body=body):
                error = model_error(status, body)
                self.assertEqual(
                    connection_error(error, model=MODEL, mode="writing"),
                    unavailable_message(status),
                )

    def test_optional_mode_and_model_and_legacy_call(self):
        error = model_error()
        self.assertEqual(connection_error(error), unavailable_message(mode="", model=""))
        self.assertEqual(connection_error(error, model=MODEL), unavailable_message(mode=""))
        self.assertEqual(
            connection_error(error, mode="chat"), unavailable_message(mode="聊天模式", model=""),
        )
        self.assertEqual(
            connection_error(error, model=MODEL, mode="unknown"),
            unavailable_message(mode=""),
        )

    def test_response_json_and_serialized_body(self):
        for body in (None, {}, "not json"):
            with self.subTest(body=body):
                error = model_error()
                error.status_code = None
                error.body = body
                error.response = SimpleNamespace(
                    status_code=404,
                    json=lambda: {"error": {"message": "unknown model id sk-private-key"}},
                )
                self.assertEqual(
                    connection_error(error, model=MODEL, mode="writing"),
                    unavailable_message(404),
                )
        error = model_error(body=json.dumps({"error": {"code": "model_not_found"}}))
        self.assertEqual(connection_error(error), unavailable_message(mode="", model=""))

    def test_generic_400_does_not_echo_private_or_unrecognized_fields(self):
        for body in (
            {"error": {"message": "Invalid prompt PRIVATE-PROMPT sk-private-key"}},
            {"prompt": "model_not_found PRIVATE-PROMPT", "api_key": "sk-private-key"},
            {"error": {"message": {"secret": "unknown model"}, "type": ["invalid model"]}},
            ["model_not_found", "PRIVATE-PROMPT", "sk-private-key"],
            "unknown model PRIVATE-PROMPT sk-private-key",
        ):
            with self.subTest(body=body):
                error = model_error(body=body)
                error.response = Mock()
                error.response.json.side_effect = ValueError("PRIVATE-PROMPT sk-private-key")
                self.assertEqual(connection_error(error), GENERIC_400)
                self.assertEqual(connection_error(error, model=MODEL, mode="writing"), GENERIC_400)

    def test_other_http_errors_keep_existing_messages(self):
        for status, expected in (
            (401, "认证失败（HTTP 401），请检查密钥和模型权限。"),
            (403, "认证失败（HTTP 403），请检查密钥和模型权限。"),
            (404, "接口或模型不存在（HTTP 404），请检查基础地址与模型 ID。"),
            (429, "接口限流或额度不足（HTTP 429），请稍后重试或检查账户额度。"),
            (500, "接口请求失败（HTTP 500），请检查服务状态。"),
        ):
            with self.subTest(status=status):
                self.assertEqual(connection_error(model_error(status, {})), expected)


class CatalogRefreshTests(unittest.TestCase):
    def test_live_catalog_removes_retired_models_and_keeps_context(self):
        existing = [
            {"id": MODEL, "context_window": 64000, "context_source": "manual"},
            {"id": LIVE_MODEL, "context_window": 200000, "context_source": "manual"},
            {"id": "cached-context", "context_window": 120000, "context_source": "api"},
            {"id": "updated-context", "context_window": 64000, "context_source": "api"},
        ]
        incoming = [
            {"id": LIVE_MODEL, "context_window": 100000, "context_source": "api"},
            {"id": "cached-context"},
            {"id": "updated-context", "context_window": 128000, "context_source": "api"},
            {"id": "new-model"},
        ]
        before = json.dumps([existing, incoming])
        result = {item["id"]: item for item in ApiProfiles.merge_catalog(existing, incoming)}
        self.assertEqual(set(result), {item["id"] for item in incoming})
        self.assertEqual(result[LIVE_MODEL], existing[1])
        self.assertEqual(result["cached-context"], existing[2])
        self.assertEqual(result["updated-context"], incoming[2])
        self.assertEqual(before, json.dumps([existing, incoming]))

    def test_empty_catalog_preserves_cache_and_legacy_string_ids(self):
        existing = [MODEL, {"id": LIVE_MODEL, "context_window": 200000, "context_source": "manual"}]
        self.assertEqual(ApiProfiles.merge_catalog(existing, []), ApiProfiles.normalize_catalog(existing))
        self.assertEqual(
            ApiProfiles.merge_catalog(existing, [LIVE_MODEL]),
            ApiProfiles.normalize_catalog(existing[1:]),
        )


class WritingPromptTests(unittest.TestCase):
    def test_skills_are_not_project_files_and_are_loaded_only_as_needed(self):
        prompt = PROMPTS["writing"]
        for rule in (
            "/skills/ 是内置学术写作规范目录，不属于用户的项目文件",
            "查看项目目录、统计或介绍项目文件时，忽略 /skills/",
            "只查看并汇报用户项目中的实际文件",
            "仅在执行学术起草、润色、修改、结构审阅等专业写作任务时",
            "按需读取 /skills/academic-writing/SKILL.md 及对应参考文档",
            "简单的项目文件浏览或常规问答无需预读 /skills/",
        ):
            self.assertIn(rule, prompt)


def save_test_profile(bridge):
    result = json.loads(bridge.save(json.dumps({
        "name": "Test API", "provider": "openai", "base_url": "https://example.invalid/v1",
        "api_key": "sk-test-only", "system_role": "system",
        "models": [
            {"id": MODEL, "context_window": 64000, "context_source": "manual"},
            {"id": LIVE_MODEL, "context_window": 200000, "context_source": "manual"},
        ],
        "selections": {
            "chat": {"model": LIVE_MODEL},
            "writing": {"model": MODEL},
        },
    })))
    assert result["ok"], result
    return result["profile_id"]


class SettingsAndRequestTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="firefly-model-errors-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bridge = SettingsBridge(None, path=self.root / ".env", environ={})
        self.profile_id = save_test_profile(self.bridge)
        self.completed = []
        self.bridge.completed.connect(lambda raw: self.completed.append(json.loads(raw)))

    def finish_models(self, models, *, changed_connection=False):
        values = dict(self.bridge.profiles.profile(self.profile_id)["values"])
        if changed_connection:
            values["OPENAI_BASE_URL"] = "https://other.invalid/v1"
        worker = Mock(
            profile_id=self.profile_id, operation="models", values=values,
            result={"ok": True, "operation": "models", "models": models, "message": "模型已获取。"},
        )
        self.bridge.worker = worker
        self.bridge.finish()
        worker.deleteLater.assert_called_once()
        self.assertIsNone(self.bridge.worker)
        return self.completed[-1]

    def test_refresh_warns_only_for_missing_selection_and_keeps_selection_until_user_switches(self):
        before = copy.deepcopy(self.bridge.profiles.data["selections"])
        result = self.finish_models([{"id": LIVE_MODEL, "context_window": 100000, "context_source": "api"}])
        self.assertTrue(result["ok"])
        self.assertIn(f"写作模式所选模型「{MODEL}」已失效", result["message"])
        self.assertNotIn("聊天模式", result["message"])
        self.assertEqual(self.bridge.profiles.data["selections"], before)
        self.assertEqual(result["models"], [
            {"id": LIVE_MODEL, "context_window": 200000, "context_source": "manual"},
        ])
        saved = json.loads(self.bridge.selectModel("writing", self.profile_id, LIVE_MODEL))
        self.assertTrue(saved["ok"])
        self.assertEqual(self.bridge.profiles.model_settings("writing")["FIREFLY_MODEL"], LIVE_MODEL)
        self.assertEqual(self.bridge.profiles.data["selections"]["chat"], before["chat"])
        restored = ApiProfiles(self.bridge.profiles.path, environ={})
        self.assertEqual(restored.snapshot(), self.bridge.profiles.snapshot())

    def test_refresh_reports_both_modes_and_preserves_warning_on_cache_write_failure(self):
        with patch.object(self.bridge.profiles, "commit", side_effect=OSError("test")):
            result = self.finish_models(["new-model"])
        self.assertIn("本地缓存写入失败", result["message"])
        self.assertIn(f"聊天模式所选模型「{LIVE_MODEL}」已失效", result["message"])
        self.assertIn(f"写作模式所选模型「{MODEL}」已失效", result["message"])

    def test_empty_refresh_preserves_cache_without_marking_selection_invalid(self):
        before = self.bridge.profiles.snapshot()
        result = self.finish_models([])
        self.assertEqual(result["models"], before["profiles"][0]["models"])
        self.assertEqual(result["settings"]["selections"], before["selections"])
        self.assertNotIn("已失效", result["message"])

    def test_changed_connection_does_not_inherit_context_or_invalidate_saved_selection(self):
        before = self.bridge.current_snapshot()
        result = self.finish_models([LIVE_MODEL], changed_connection=True)
        self.assertEqual(result["models"], ApiProfiles.normalize_catalog([LIVE_MODEL]))
        self.assertEqual(result["settings"], before)
        self.assertNotIn("已失效", result["message"])

    def test_refresh_does_not_warn_for_selection_on_another_profile(self):
        other = json.loads(self.bridge.save(json.dumps({
            "name": "Other API", "provider": "openai", "base_url": "https://other.invalid/v1",
            "api_key": "sk-other-test", "models": [],
        })))
        self.assertTrue(other["ok"])
        switched = json.loads(self.bridge.selectModel("chat", other["profile_id"], MODEL))
        self.assertTrue(switched["ok"])
        result = self.finish_models([LIVE_MODEL])
        self.assertIn("写作模式", result["message"])
        self.assertNotIn("聊天模式", result["message"])

    def test_settings_worker_includes_model_without_leaking_provider_details(self):
        worker = SettingsWorker("test", {"FIREFLY_MODEL": MODEL}, None)
        with patch.object(worker, "execute", new=AsyncMock(side_effect=model_error())):
            asyncio.run(worker.perform())
        self.assertEqual(worker.result, {
            "ok": False, "operation": "test", "message": unavailable_message(mode=""),
        })

    def test_request_worker_reports_mode_and_both_model_attribute_variants(self):
        for compose in (False, True):
            for mode, name in (("chat", "聊天模式"), ("writing", "写作模式")):
                for model in (
                    SimpleNamespace(model_name=MODEL, model="unused-alias"),
                    SimpleNamespace(model_name="", model=MODEL),
                ):
                    with self.subTest(compose=compose, mode=mode, model=model):
                        worker = RequestWorker(
                            {"id": "test", "mode": mode}, "查看项目", model, self.root, None,
                            message_id=1, attachments=[], compose=compose,
                        )
                        results = []
                        signal = worker.composeCompleted if compose else worker.completed
                        signal.connect(lambda *args: results.append(args))
                        with patch("fireflyccw.conversation.window.open_agent", side_effect=model_error()):
                            worker.run()
                        expected = unavailable_message(mode=name)
                        self.assertEqual(results[-1][-1], f"压缩未完成：{expected}" if compose else expected)


class ModelPickerWebEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-model-picker-")
        root = Path(self.temporary.name)
        self.window = ConversationWindow(
            root=root / "data", model_factory=lambda mode: OfflineModel(),
            settings_path=root / ".env", settings_environ={},
        )
        self.profile_id = save_test_profile(self.window.settings)
        self.window.show()
        self.until("Boolean(window.fireflyUIState)")

    def tearDown(self):
        window = getattr(self, "window", None)
        if window is not None:
            window.shutdown()
            window.hide()
            window.close()
            window.deleteLater()
        self.window = None
        self.bridge = None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.temporary.cleanup()

    def js(self, code):
        loop, results = QEventLoop(), []
        self.window.view.page().runJavaScript(code, lambda value: (results.append(value), loop.quit()))
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(3000)
        loop.exec()
        timer.stop()
        self.assertTrue(results, "WebEngine callback timed out")
        return results[0]

    def until(self, condition):
        for _ in range(200):
            if self.js(condition):
                return
            loop = QEventLoop()
            QTimer.singleShot(25, loop.quit)
            loop.exec()
        self.fail(f"Timed out: {condition}")

    def test_writing_picker_refresh_removes_retired_model_and_switches_immediately(self):
        saved = json.loads(self.window.settings.selectModel("chat", self.profile_id, MODEL))
        self.assertTrue(saved["ok"])
        self.window.bridge.switchMode("writing")
        self.until("state.mode === 'writing'")
        self.js("$('model').click()")
        self.until("$('model-picker').open")
        with patch.object(SettingsWorker, "fetch_models", new=AsyncMock(return_value=[{"id": LIVE_MODEL}])):
            self.js("$('picker-refresh').click()")
            self.until(f"!settingsBusy && $('picker-list').children.length === 1 && $('picker-list').children[0].title === '{LIVE_MODEL}'")
        self.assertEqual(
            json.loads(self.js("JSON.stringify(Array.from($('picker-list').children, el => el.title))")),
            [LIVE_MODEL],
        )
        self.assertIn(MODEL, self.js("$('picker-status').textContent"))
        self.js("$('picker-list').querySelector('button').click()")
        self.until(f"!$('model-picker').open && $('model').textContent.includes('{LIVE_MODEL}')")
        self.assertEqual(
            self.window.settings.profiles.data["selections"],
            {
                "chat": {"profile_id": self.profile_id, "model": MODEL},
                "writing": {"profile_id": self.profile_id, "model": LIVE_MODEL},
            },
        )

    def test_settings_refresh_keeps_only_live_unsaved_manual_context_and_save_does_not_revive_models(self):
        self.js("openSettings('models')")
        self.until("$('settings-dialog').open")
        self.js(f"openApiEditor('{self.profile_id}')")
        self.js(
            f"settingsModels.find(model => model.id === '{LIVE_MODEL}').context_window = 300000;"
            "renderModelCatalog()"
        )
        with patch.object(SettingsWorker, "fetch_models", new=AsyncMock(return_value=[{"id": LIVE_MODEL}])):
            self.js("$('fetch-models').click()")
            self.until(f"!settingsBusy && settingsModels.length === 1 && settingsModels[0].id === '{LIVE_MODEL}'")
        self.assertEqual(self.js("settingsModels[0].context_window"), 300000)
        self.assertIn("写作模式", self.js("$('settings-status').textContent"))
        self.js("closePicker()")
        self.until("!$('model-picker').open")
        self.js("$('settings-form').requestSubmit()")
        self.until("$('settings-form').hidden && !settingsBusy")
        self.js(f"openApiEditor('{self.profile_id}')")
        self.assertEqual(
            json.loads(self.js("JSON.stringify(settingsModels.map(model => model.id))")),
            [LIVE_MODEL],
        )
        self.assertEqual(self.js("settingsModels[0].context_window"), 300000)
        self.assertEqual(
            self.window.settings.profiles.profile(self.profile_id)["models"],
            [{"id": LIVE_MODEL, "context_window": 300000, "context_source": "manual"}],
        )


if __name__ == "__main__":
    unittest.main()
