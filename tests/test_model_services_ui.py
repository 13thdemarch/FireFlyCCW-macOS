"""Qt WebEngine coverage for the model services settings UI."""

import json
import copy
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.window import ConversationWindow
from fireflyccw.smoke import OfflineModel


ROOT = Path(__file__).resolve().parents[1]


class ModelServicesWebEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-model-services-")
        self.root = Path(self.temporary.name)
        self.window = ConversationWindow(
            root=self.root / "data",
            model_factory=lambda mode: OfflineModel(),
            settings_path=self.root / ".env",
            settings_environ={},
        )
        saved = json.loads(self.window.settings.save(json.dumps({
            "name": "自用",
            "provider": "openai",
            "base_url": "http://127.0.0.1:18081/v1",
            "api_key": "sk-test-only",
            "system_role": "system",
            "models": [
                {"id": "chat-model", "context_window": 128000, "context_source": "manual"},
                {"id": "chat-model-2", "context_window": 128000, "context_source": "manual"},
                {"id": "writing-model", "context_window": 200000, "context_source": "manual"},
                {"id": "image-model", "context_window": 64000, "context_source": "manual"},
            ],
            "selections": {
                "chat": {"model": "chat-model"},
                "writing": {"model": "writing-model"},
                "image": {"model": "image-model"},
            },
        })))
        self.assertTrue(saved["ok"], saved)
        self.profile_id = saved["profile_id"]
        backup = json.loads(self.window.settings.save(json.dumps({
            "name": "备用",
            "provider": "anthropic",
            "base_url": "https://api.anthropic.com",
            "api_key": "sk-backup",
            "models": [{"id": "backup-model", "context_window": 64000, "context_source": "manual"}],
        })))
        self.assertTrue(backup["ok"], backup)
        self.backup_id = backup["profile_id"]
        self.window.show()
        self.until(lambda: self.js("Boolean(window.fireflyUIState)"))

    def tearDown(self):
        window = getattr(self, "window", None)
        if window is not None:
            window.shutdown()
            window.hide()
            window.close()
            window.deleteLater()
        self.window = None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.temporary.cleanup()

    def js(self, code):
        box = []
        loop = QEventLoop()
        self.window.view.page().runJavaScript(code, lambda value: (box.append(value), loop.quit()))
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        self.assertTrue(box, "WebEngine JavaScript callback timed out")
        return box[0]

    def until(self, predicate, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            loop = QEventLoop()
            QTimer.singleShot(25, loop.quit)
            loop.exec()
        self.fail("Timed out waiting for WebEngine state")

    def open_models(self):
        self.js("openSettings('models')")
        self.until(lambda: self.js("$('settings-dialog').open && !$('provider-home').hidden"))

    def test_home_renders_routing_cards_and_provider_details(self):
        self.open_models()
        self.assertEqual(self.js("$('model-routing-grid').querySelectorAll('.model-route-card').length"), 4)
        for mode, model in (("chat", "chat-model"), ("writing", "writing-model"), ("image", "image-model")):
            self.assertEqual(self.js(f"document.querySelector('[data-route-mode=\\\"{mode}\\\"] .model-route-model').textContent"), model)
            self.assertFalse(self.js(f"document.querySelector('[data-route-mode=\\\"{mode}\\\"] .model-route-model').classList.contains('is-empty')"))
        card = f"document.querySelector('.provider-card[data-id=\\\"{self.profile_id}\\\"]')"
        text = self.js(f"{card}.textContent")
        self.assertIn("自用", text)
        self.assertIn("OpenAI 兼容", text)
        self.assertIn("已就绪", text)
        self.assertIn("127.0.0.1:18081/v1", text)
        self.assertIn("已缓存 4 个模型", text)
        self.assertEqual(self.js(f"{card}.querySelectorAll('.provider-usage-badge').length"), 3)

    def test_route_card_switch_updates_ui_and_settings_immediately(self):
        self.open_models()
        self.js("document.querySelector('[data-route-mode=\\\"chat\\\"]').click()")
        self.until(lambda: self.js("$('model-picker').open"))
        self.js("Array.from($('picker-list').children).find(button => button.title === 'chat-model-2').click()")
        self.until(lambda: self.js("!$('model-picker').open && document.querySelector('[data-route-mode=\\\"chat\\\"] .model-route-model').textContent === 'chat-model-2'"))
        self.assertEqual(self.window.settings.profiles.data["selections"]["chat"]["model"], "chat-model-2")

    def test_companion_model_follows_chat_then_can_be_cleared(self):
        profiles = self.window.settings.profiles
        self.assertIsNone(profiles.companion_selection())
        self.assertEqual(profiles.model_settings("companion")["FIREFLY_MODEL"], "chat-model")
        selected = json.loads(self.window.settings.selectModel("companion", self.profile_id, "chat-model-2"))
        self.assertTrue(selected["ok"], selected)
        self.assertEqual(profiles.companion_selection()["model"], "chat-model-2")
        self.assertEqual(profiles.model_settings("companion")["FIREFLY_MODEL"], "chat-model-2")
        saved = json.loads(self.window.settings.save(json.dumps({
            "id": self.profile_id,
            "name": "自用改名",
            "provider": "openai",
            "base_url": "http://127.0.0.1:18081/v1",
            "api_key": "",
            "models": [],
            "selections": {
                "chat": {"model": "chat-model"},
                "writing": {"model": "writing-model"},
                "image": {"model": "image-model"},
            },
        })))
        self.assertTrue(saved["ok"], saved)
        self.assertEqual(profiles.companion_selection()["model"], "chat-model-2")
        cleared = json.loads(self.window.settings.clearModel("companion"))
        self.assertTrue(cleared["ok"], cleared)
        self.assertIsNone(profiles.companion_selection())
        self.assertEqual(profiles.model_settings("companion")["FIREFLY_MODEL"], "chat-model")

    def test_avatar_companion_model_label_switches_and_restores_follow_mode(self):
        self.js("openSettings('avatar')")
        self.until(lambda: self.js("$('settings-dialog').open && !$('avatar-settings').hidden"))
        self.assertIn("跟随对话模型", self.js("$('avatar-screen-model-label').textContent"))
        self.js("$('avatar-screen-model-pick').click()")
        self.until(lambda: self.js("$('model-picker').open"))
        self.js("Array.from($('picker-list').children).find(button => button.title === 'chat-model-2').click()")
        self.until(lambda: self.js("$('avatar-screen-model-label').textContent.includes('chat-model-2')"))
        self.assertFalse(self.js("$('avatar-screen-model-follow').hidden"))
        self.assertEqual(self.js("$('preferences-status').dataset.tone"), "success")
        self.assertTrue(self.js("$('preferences-status').textContent.length > 0"))
        self.js("$('avatar-screen-model-follow').click()")
        self.until(lambda: self.js("$('avatar-screen-model-follow').hidden"))
        self.assertIn("跟随对话模型", self.js("$('avatar-screen-model-label').textContent"))
        self.assertEqual(self.js("$('preferences-status').dataset.tone"), "success")

    def test_random_interval_inputs_allow_partial_typing_then_commit(self):
        self.js("openSettings('avatar')")
        self.until(lambda: self.js("$('settings-dialog').open && !$('avatar-settings').hidden"))
        self.js("$('avatar-screen-random-interval').checked = true; $('avatar-screen-random-interval').dispatchEvent(new Event('change', {bubbles: true}))")
        self.js("$('avatar-screen-interval-min').value = '3'; $('avatar-screen-interval-min').dispatchEvent(new Event('input', {bubbles: true}))")
        self.assertEqual(self.js("$('avatar-screen-interval-min').value"), "3")
        self.js("$('avatar-screen-interval-min').dispatchEvent(new Event('change', {bubbles: true}))")
        self.assertEqual(self.js("$('avatar-screen-interval-min').value"), "20")
        self.js("$('avatar-screen-interval-min').value = '30'; $('avatar-screen-interval-min').dispatchEvent(new Event('input', {bubbles: true})); $('avatar-screen-interval-max').value = '90'; $('avatar-screen-interval-max').dispatchEvent(new Event('input', {bubbles: true}))")
        self.assertEqual(self.js("$('avatar-screen-random-preview').textContent"), "每次在 30–90 秒之间随机触发")
        self.js("$('avatar-screen-interval-min').value = '700'; $('avatar-screen-interval-min').dispatchEvent(new Event('change', {bubbles: true}))")
        self.until(lambda: self.window.preferences.current()["screen_companion_interval_min"] == 700)
        self.assertEqual(self.js("$('avatar-screen-interval-max').value"), "700")
        self.assertEqual(self.window.preferences.current()["screen_companion_interval_max"], 700)

    def test_delete_requires_confirmation_and_cancel_preserves_profile(self):
        self.open_models()
        selector = f".provider-card[data-id=\\\"{self.backup_id}\\\"] .provider-delete"
        self.js(f"document.querySelector('{selector}').click()")
        self.until(lambda: self.js("$('confirm-dialog').open"))
        self.assertEqual(self.js("$('confirm-title').textContent"), "删除模型提供商")
        self.assertIn("不会删除已产生的聊天记录", self.js("$('confirm-message').textContent + $('confirm-detail').textContent"))
        self.js("$('confirm-cancel').click()")
        self.until(lambda: self.js("!$('confirm-dialog').open"))
        self.assertIsNotNone(self.window.settings.profiles.profile(self.backup_id))
        self.js(f"document.querySelector('{selector}').click()")
        self.until(lambda: self.js("$('confirm-dialog').open"))
        self.js("$('confirm-ok').click()")
        self.until(lambda: self.js(f"!document.querySelector('.provider-card[data-id=\\\"{self.backup_id}\\\"]')"))
        self.assertIsNone(self.window.settings.profiles.profile(self.backup_id))
        data = copy.deepcopy(self.window.settings.profiles.data)
        data["selections"] = {"chat": None, "writing": None, "image": None}
        self.window.settings.profiles.commit(data)
        self.js("openSettings('models')")
        self.until(lambda: self.js("$('provider-count').textContent === '1 个'"))
        selector = f".provider-card[data-id=\\\"{self.profile_id}\\\"] .provider-delete"
        self.js(f"document.querySelector('{selector}').click()")
        self.until(lambda: self.js("$('confirm-dialog').open"))
        self.js("$('confirm-ok').click()")
        self.until(lambda: self.js(f"!document.querySelector('.provider-card[data-id=\\\"{self.profile_id}\\\"]')"))
        for mode in ("chat", "writing", "image"):
            route = f"document.querySelector('[data-route-mode=\\\"{mode}\\\"]')"
            self.assertEqual(self.js(f"{route} .querySelector('.model-route-provider').textContent"), "请先添加提供商")
            self.assertTrue(self.js(f"{route} .querySelector('.model-route-model').classList.contains('is-empty')"))

    def test_editor_cards_keep_ids_and_use_open_state_for_existing_key(self):
        self.open_models()
        self.js(f"document.querySelector('.provider-card[data-id=\\\"{self.profile_id}\\\"] .provider-edit').click()")
        self.until(lambda: self.js("!$('settings-form').hidden"))
        self.assertTrue(self.js("$('api-model-options').open"))
        self.assertEqual(
            self.js("$('api-model-options').querySelector('.editor-summary-state').textContent"),
            "已缓存 4 个模型",
        )
        for element_id in (
            "settings-form", "settings-fields", "api-name", "api-provider", "api-url", "api-url-help",
            "api-key", "key-visibility", "api-key-help", "api-model-options", "fetch-models", "api-cache-status",
            "model-catalog", "api-model", "api-advanced", "api-system-role", "settings-status", "test-api",
            "cancel-api", "editor-cancel", "save-settings",
        ):
            self.assertTrue(self.js(f"Boolean($('{element_id}'))"), element_id)
        self.js("$('editor-cancel').click()")
        self.until(lambda: self.js("!$('settings-form').hidden") is False)
        self.js("$('add-api').click()")
        self.until(lambda: self.js("!$('settings-form').hidden"))
        self.assertFalse(self.js("$('api-model-options').open"))
        self.js("$('api-name').value = '新提供商'; $('api-url').value = 'https://example.invalid/v1'; $('api-key').value = 'sk-new';")
        self.js("$('save-settings').click()")
        self.until(lambda: self.js("$('settings-form').hidden && $('provider-list').textContent.includes('新提供商')"))
        self.assertEqual(self.js("$('provider-count').textContent"), "3 个")


if __name__ == "__main__":
    unittest.main()
