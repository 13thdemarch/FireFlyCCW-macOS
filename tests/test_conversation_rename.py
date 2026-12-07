"""Conversation title rename coverage for storage, bridge, and the Qt WebEngine UI."""

import json
import sqlite3
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.store import ConversationStore
from fireflyccw.conversation.window import ConversationBridge, ConversationWindow
from fireflyccw.smoke import OfflineModel


class ConversationRenameStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-rename-store-")
        self.root = Path(self.temporary.name)
        self.store = ConversationStore(self.root)

    def tearDown(self):
        self.store.close()
        self.temporary.cleanup()

    def test_rename_cleans_truncates_and_marks_custom_title(self):
        key = self.store.create("chat", title="原始标题")
        item = self.store.rename(key, "  新   标题\n和更多内容  ")
        self.assertEqual(item["title"], "新 标题 和更多内容")
        self.assertEqual(item["custom_title"], 1)

        item = self.store.rename(key, "x" * 40)
        self.assertEqual(item["title"], "x" * 36)

    def test_rename_rejects_empty_and_missing_conversations(self):
        key = self.store.create("chat")
        for title in ("", "   \n\t"):
            with self.assertRaisesRegex(ValueError, "会话标题不能为空。"):
                self.store.rename(key, title)
        with self.assertRaisesRegex(ValueError, "会话不存在"):
            self.store.rename("missing", "标题")

    def test_rename_does_not_change_updated_at_or_sorting(self):
        first = self.store.create("chat", title="先创建")
        second = self.store.create("chat", title="后创建")
        before = self.store.get(first)
        self.assertEqual([item["id"] for item in self.store.list("chat")], [second, first])
        self.store.rename(first, "改名")
        after = self.store.get(first)
        self.assertEqual(after["updated_at"], before["updated_at"])
        self.assertEqual([item["id"] for item in self.store.list("chat")], [second, first])

    def test_custom_title_survives_first_append_and_submit(self):
        appended = self.store.create("chat", title="空会话")
        self.store.rename(appended, "手动命名")
        self.store.append(appended, "user", "第一条消息")
        self.assertEqual(self.store.get(appended)["title"], "手动命名")

        submitted = self.store.create("writing", title="空写作会话")
        self.store.rename(submitted, "写作手动命名")
        self.store.submit(submitted, "第一条写作消息")
        self.assertEqual(self.store.get(submitted)["title"], "写作手动命名")

    def test_old_database_without_custom_title_is_migrated(self):
        self.store.close()
        db_path = self.root / "conversations.sqlite"
        for suffix in ("", "-wal", "-shm"):
            (self.root / f"conversations.sqlite{suffix}").unlink(missing_ok=True)
        db = sqlite3.connect(db_path)
        try:
            db.executescript("""
                CREATE TABLE projects (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL,
                    workspace_path TEXT NOT NULL DEFAULT '',
                    archived INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now'))
                );
                CREATE TABLE conversations (
                    id TEXT PRIMARY KEY, mode TEXT NOT NULL, title TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT '', archived INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now')),
                    workspace_path TEXT NOT NULL DEFAULT '', project_id TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE messages (
                    id INTEGER PRIMARY KEY, conversation_id TEXT NOT NULL,
                    role TEXT NOT NULL, content TEXT NOT NULL
                );
                CREATE TABLE attachments (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL,
                    name TEXT NOT NULL, stored_name TEXT NOT NULL,
                    size INTEGER NOT NULL, mime TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%f','now'))
                );
                INSERT INTO conversations(id, mode, title) VALUES ('legacy', 'chat', '旧标题');
            """)
        finally:
            db.close()
        store = ConversationStore(self.root)
        try:
            self.assertEqual(store.get("legacy")["title"], "旧标题")
            self.assertEqual(store.get("legacy")["custom_title"], 0)
            self.assertEqual(store.rename("legacy", "新标题")["title"], "新标题")
        finally:
            store.close()


class ConversationRenameBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-rename-bridge-")
        self.bridge = ConversationBridge(None, root=Path(self.temporary.name))

    def tearDown(self):
        self.bridge.stop_memory()
        self.bridge.store.close()
        self.temporary.cleanup()

    def test_chat_and_writing_rename_and_notice(self):
        chat = self.bridge.store.create("chat", title="聊天")
        writing = self.bridge.store.create("writing", title="写作")
        self.bridge.renameConversation(chat, "聊天新标题")
        self.assertEqual(self.bridge.store.get(chat)["title"], "聊天新标题")

        self.bridge.notice = "旧提示"
        self.bridge.renameConversation(writing, "写作新标题")
        self.assertEqual(self.bridge.store.get(writing)["title"], "写作新标题")
        self.assertEqual(self.bridge.notice, "")

        self.bridge.renameConversation(chat, "   ")
        self.assertEqual(self.bridge.notice, "会话标题不能为空。")

    def test_rename_is_allowed_while_busy(self):
        key = self.bridge.store.create("chat", title="忙碌会话")
        self.bridge.busy_id = key
        self.bridge.renameConversation(key, "忙碌时改名")
        self.assertEqual(self.bridge.store.get(key)["title"], "忙碌时改名")
        self.assertEqual(self.bridge.notice, "")


class ConversationRenameWebEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.app.processEvents()
        cls.app.quit()

    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-rename-web-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.window = ConversationWindow(
            root=self.root,
            model_factory=lambda mode: OfflineModel(),
            settings_path=self.root / ".env",
            settings_environ={},
        )
        self.addCleanup(self._cleanup_window)
        self.window.show()
        self.until(lambda: self.js("Boolean(window.fireflyUIState)"))

    def _cleanup_window(self):
        self.window.shutdown()
        self.window.hide()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def js(self, code):
        box = []
        loop = QEventLoop()
        self.window.view.page().runJavaScript(code, lambda value: (box.append(value), loop.quit()))
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        self.assertTrue(box, "WebEngine JavaScript callback timed out")
        return box[0]

    def until(self, predicate, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Timed out waiting for WebEngine state")

    def show_conversation(self, mode, title):
        key = self.window.bridge.store.create(mode, title=title)
        item = self.window.bridge.store.get(key)
        self.window.bridge.mode = mode
        self.window.bridge.active[mode] = key
        if mode == "writing":
            self.window.bridge.active_project = item["project_id"]
        self.window.bridge.publish()
        self.until(lambda: self.js(
            f"Boolean(document.querySelector('[data-conversation-id=\\\"{key}\\\"]'))"
        ))
        return key

    def test_chat_and_writing_rows_have_rename_buttons(self):
        chat = self.show_conversation("chat", "聊天标题")
        self.assertEqual(self.js(
            f"document.querySelector('[data-conversation-id=\\\"{chat}\\\"] .history-action[aria-label=\\\"重命名\\\"]') !== null"
        ), True)

        writing = self.show_conversation("writing", "写作标题")
        self.assertEqual(self.js(
            f"document.querySelector('[data-conversation-id=\\\"{writing}\\\"] .history-action[aria-label=\\\"重命名\\\"]') !== null"
        ), True)

    def test_click_rename_enter_updates_sidebar_and_database(self):
        key = self.show_conversation("chat", "原聊天标题")
        selector = f"[data-conversation-id=\\\"{key}\\\"]"
        self.js(f"document.querySelector('{selector} .history-action[aria-label=\\\"重命名\\\"]').click()")
        self.assertTrue(self.js(
            f"document.activeElement === document.querySelector('{selector} .history-rename-input')"
        ))
        self.js(f"""(() => {{
            const input = document.querySelector('{selector} .history-rename-input');
            input.value = '  新   聊天标题  ';
            input.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}));
        }})()""")
        self.until(lambda: self.window.bridge.store.get(key)["title"] == "新 聊天标题")
        self.until(lambda: self.js(
            f"document.querySelector('{selector} .history-title')?.textContent === '新 聊天标题'"
        ))

    def test_publish_during_rename_preserves_draft_until_enter(self):
        key = self.show_conversation("chat", "原聊天标题")
        selector = f"[data-conversation-id=\\\"{key}\\\"]"
        self.js(f"document.querySelector('{selector} .history-title').dispatchEvent(new MouseEvent('dblclick', {{bubbles: true}}))")
        self.js(f"""(() => {{
            const input = document.querySelector('{selector} .history-rename-input');
            input.value = '未提交到一半';
            input.dispatchEvent(new Event('input', {{bubbles: true}}));
        }})()""")
        self.window.bridge.publish()
        self.until(lambda: self.js(
            f"document.querySelector('{selector} .history-rename-input')?.value === '未提交到一半'"
        ))
        self.assertEqual(self.window.bridge.store.get(key)["title"], "原聊天标题")
        self.js(f"""(() => {{
            document.querySelector('{selector} .history-rename-input')
                .dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}));
        }})()""")
        self.until(lambda: self.window.bridge.store.get(key)["title"] == "未提交到一半")

    def test_double_click_inactive_writing_session_can_rename(self):
        current = self.window.bridge.store.create("writing", title="当前写作会话")
        current_item = self.window.bridge.store.get(current)
        other = self.window.bridge.store.create(
            "writing", title="待改名写作会话", project_id=current_item["project_id"]
        )
        self.window.bridge.mode = "writing"
        self.window.bridge.active["writing"] = current
        self.window.bridge.active_project = current_item["project_id"]
        self.window.bridge.publish()
        self.until(lambda: self.js(
            f"Boolean(document.querySelector('[data-conversation-id=\\\"{other}\\\"]'))"
        ))
        selector = f"[data-conversation-id=\\\"{other}\\\"]"
        self.js(f"""(() => {{
            const title = document.querySelector('{selector} .history-title');
            title.click();
            title.dispatchEvent(new MouseEvent('dblclick', {{bubbles: true}}));
        }})()""")
        self.until(lambda: self.js(
            f"Boolean(document.querySelector('{selector} .history-rename-input'))"
        ))
        self.js(f"""(() => {{
            const input = document.querySelector('{selector} .history-rename-input');
            input.value = '写作会话已改名';
            input.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', bubbles: true}}));
        }})()""")
        self.until(lambda: self.window.bridge.store.get(other)["title"] == "写作会话已改名")

    def test_double_click_escape_and_empty_blur_are_silent(self):
        key = self.show_conversation("chat", "保持原标题")
        selector = f"[data-conversation-id=\\\"{key}\\\"]"
        self.js(f"document.querySelector('{selector} .history-title').dispatchEvent(new MouseEvent('dblclick', {{bubbles: true}}))")
        self.assertTrue(self.js(f"Boolean(document.querySelector('{selector} .history-rename-input'))"))
        self.js(f"document.querySelector('{selector} .history-rename-input').dispatchEvent(new KeyboardEvent('keydown', {{key: 'Escape', bubbles: true}}))")
        self.assertEqual(self.window.bridge.store.get(key)["title"], "保持原标题")
        self.assertTrue(self.js(f"document.querySelector('{selector} .history-title')?.textContent === '保持原标题'"))

        self.js(f"document.querySelector('{selector} .history-title').dispatchEvent(new MouseEvent('dblclick', {{bubbles: true}}))")
        self.window.bridge.notice = ""
        self.window.bridge.publish()
        self.js(f"""(() => {{
            const input = document.querySelector('{selector} .history-rename-input');
            input.value = '   ';
            input.dispatchEvent(new Event('blur', {{bubbles: true}}));
        }})()""")
        self.assertEqual(self.window.bridge.store.get(key)["title"], "保持原标题")
        self.assertEqual(self.window.bridge.notice, "")
        self.assertEqual(self.js("document.getElementById('notice').textContent"), "")

    def test_composing_enter_does_not_submit(self):
        key = self.show_conversation("chat", "输入法标题")
        selector = f"[data-conversation-id=\\\"{key}\\\"]"
        self.js(f"document.querySelector('{selector} .history-title').dispatchEvent(new MouseEvent('dblclick', {{bubbles: true}}))")
        self.js(f"""(() => {{
            const input = document.querySelector('{selector} .history-rename-input');
            input.value = '尚未提交';
            input.dispatchEvent(new KeyboardEvent('keydown', {{key: 'Enter', isComposing: true, bubbles: true}}));
        }})()""")
        self.assertTrue(self.js(f"Boolean(document.querySelector('{selector} .history-rename-input'))"))
        self.assertEqual(self.window.bridge.store.get(key)["title"], "输入法标题")


if __name__ == "__main__":
    unittest.main()
