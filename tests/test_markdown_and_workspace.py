"""Tests for safe Markdown rendering and local writing project workspace folders."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QTimer, Qt
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.store import ConversationStore
from fireflyccw.conversation.window import ConversationBridge, ConversationWindow
from fireflyccw.context import read_context
from fireflyccw.review.store import ReviewStore
from fireflyccw.review.bridge import ReviewBridge
from fireflyccw.runtime import open_agent
from fireflyccw.smoke import OfflineModel


class WritingWorkspaceBackendTests(unittest.TestCase):
    def test_external_workspace_binding_isolation_and_safe_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            data_root = base / "data"
            user_folder = base / "MyPaperProject"
            user_folder.mkdir()
            (user_folder / "intro.md").write_text("# 引言\n\n第一版。\n", encoding="utf-8")
            (user_folder / ".git").mkdir()
            (user_folder / ".git" / "config").write_text("secret", encoding="utf-8")

            store = ConversationStore(data_root)
            try:
                key = store.create("writing", workspace_path=user_folder)
                item = store.get(key)
                project_id = item["project_id"]
                self.assertEqual(item["title"], "新会话")
                self.assertEqual(Path(item["workspace_path"]), user_folder.resolve())

                # Session titles follow the message; the project name stays stable.
                store.submit(key, "帮我看看引言怎么改")
                self.assertEqual(store.get(key)["title"], "帮我看看引言怎么改")
                self.assertEqual(store.get_project(project_id)["name"], "MyPaperProject")

                # open_agent mounts /skills/ out-of-band without polluting user_folder
                with open_agent(
                    "writing",
                    session=key,
                    project=project_id,
                    model=OfflineModel(),
                    data_root=data_root,
                    workspace_dir=user_folder,
                ):
                    self.assertFalse((user_folder / "skills").exists())
                    self.assertTrue((data_root / "writing" / project_id / "skills" / "academic-writing" / "SKILL.md").is_file())

                # ReviewStore operates directly on user_folder while keeping reviews.sqlite in data_root
                review = ReviewStore(data_root, project_id, files_root=user_folder)
                self.assertFalse((user_folder / "reviews.sqlite").exists())
                self.assertTrue((data_root / "writing" / project_id / "reviews.sqlite").is_file())

                tree = review.list_tree()
                paths = [entry["path"] for entry in tree]
                self.assertIn("intro.md", paths)
                self.assertFalse(any(p.startswith(".git") for p in paths))

                # Create subfolder & file inside workspace and verify depth-first tree order
                self.assertEqual(review.create_folder("chapters/sec1"), "chapters/sec1")
                self.assertEqual(review.create_file("chapters/sec1/draft.md", "# Draft\n"), "chapters/sec1/draft.md")
                self.assertTrue((user_folder / "chapters" / "sec1" / "draft.md").is_file())
                ordered = [entry["path"] for entry in review.list_tree()]
                self.assertEqual(ordered, ["chapters", "chapters/sec1", "chapters/sec1/draft.md", "intro.md"])

                # Path traversal & reserved names rejected
                with self.assertRaises(ValueError):
                    review.create_file("../escape.md")
                with self.assertRaises(ValueError):
                    review.create_file("CON.md")
                with self.assertRaises(ValueError):
                    review.create_folder("skills/hack")

                # Snapshot & rollback directly on external folder
                run_id = review.begin_run("测试修改")
                (user_folder / "intro.md").write_text("# 引言\n\n第二版。\n", encoding="utf-8")
                summary = review.finish_run(run_id)
                self.assertEqual(summary["change_count"], 1)
                review.reject_file(run_id, "intro.md")
                self.assertEqual((user_folder / "intro.md").read_text(encoding="utf-8"), "# 引言\n\n第一版。\n")

                # Deleting project record from app must NOT delete user's real folder
                store.delete(key)
                self.assertTrue(review.path.is_file())
                store.delete_project(project_id)
                self.assertFalse(review.folder.exists())
                self.assertTrue(user_folder.is_dir())
                self.assertTrue((user_folder / "intro.md").is_file())
            finally:
                store.close()

    def test_project_sessions_share_workspace_but_isolate_history_and_checkpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "data"
            workspace = Path(tmp) / "paper"
            workspace.mkdir()
            store = ConversationStore(root)
            try:
                project = store.create_project(name="研究项目", workspace_path=workspace)
                first = store.create("writing", project_id=project["id"])
                second = store.create("writing", workspace_path=workspace)
                self.assertNotEqual(first, second)
                self.assertEqual(len(store.list_projects()), 1)
                for key in (first, second):
                    self.assertEqual(store.get(key)["project_id"], project["id"])
                    self.assertEqual(store.workspace_dir(key), workspace.resolve())
                store.submit(first, "第一份提纲")
                store.append(second, "user", "独立的第二份提纲")
                self.assertEqual(store.get(first)["title"], "第一份提纲")
                self.assertEqual(store.get(second)["title"], "独立的第二份提纲")
                self.assertEqual(store.get_project(project["id"])["name"], "研究项目")
                self.assertEqual(len(store.messages(first)), 1)
                self.assertEqual(store.messages(second)[0]["content"], "独立的第二份提纲")
                for key in (first, second):
                    with open_agent("writing", session=key, project=project["id"],
                                    model=OfflineModel(), data_root=root, workspace_dir=workspace) as (agent, config):
                        self.assertEqual(json.loads(config["configurable"]["thread_id"]), ["writing", project["id"], key])
                        self.assertFalse(agent.get_state(config).values.get("messages"))
                        agent.invoke({"messages": [{"role": "user", "content": key}]}, config)
                for key, other in ((first, second), (second, first)):
                    with open_agent("writing", session=key, project=project["id"],
                                    model=OfflineModel(), data_root=root, workspace_dir=workspace) as (agent, config):
                        history = agent.get_state(config).values["messages"]
                        self.assertIn(key, [message.content for message in history])
                        self.assertNotIn(other, [message.content for message in history])
                    self.assertGreater(read_context(root, "writing", key, 200000, project=project["id"])["used"], 0)
                scope = root / "writing" / project["id"]
                self.assertTrue((scope / "checkpoints.sqlite").exists())
                self.assertFalse((root / "writing" / first).exists())
                review = ReviewStore(root, project["id"], files_root=workspace)
                run_id = review.begin_run()
                source = workspace / "attachment.txt"
                source.write_text("资料", encoding="utf-8")
                store.add_attachment(first, source)
                store.add_attachment(second, source)
                store.delete(first)
                self.assertTrue((scope / "checkpoints.sqlite").is_file())
                self.assertIsNotNone(review.run_payload(run_id))
                self.assertEqual(len(store.messages(second)), 1)
                self.assertFalse((store.attachments_root / first).exists())
                store.archive(second)
                store.delete_project(project["id"])
                self.assertFalse(scope.exists())
                self.assertFalse((store.attachments_root / second).exists())
                self.assertTrue(source.is_file())
                self.assertFalse(store.list("writing", archived=True))
                self.assertEqual(store.db.execute("SELECT COUNT(*) FROM attachments").fetchone()[0], 0)
                self.assertEqual(store.db.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)
            finally:
                store.close()

    def test_legacy_writing_migration_is_lossless_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with closing(sqlite3.connect(root / "conversations.sqlite")) as db:
                db.executescript("""
                    CREATE TABLE conversations (
                        id TEXT PRIMARY KEY,mode TEXT,title TEXT,archived INTEGER,
                        workspace_path TEXT,updated_at TEXT);
                    CREATE TABLE messages (id INTEGER PRIMARY KEY,conversation_id TEXT,role TEXT,content TEXT);
                    INSERT INTO conversations VALUES ('legacy','writing','旧项目',0,'','2026-11-01');
                    INSERT INTO conversations VALUES ('archived','writing','已归档',1,'','2026-10-01');
                    INSERT INTO conversations VALUES ('chat','chat','旧聊天',0,'','2026-11-01');
                    INSERT INTO messages VALUES (1,'legacy','user','原有消息');
                """)
            with open_agent("writing", session="legacy", project="legacy", model=OfflineModel(),
                            data_root=root) as (agent, config):
                agent.invoke({"messages": [{"role": "user", "content": "原有 checkpoint"}]}, config)
            review = ReviewStore(root, "legacy")
            run = review.begin_run()
            for _ in range(2):
                store = ConversationStore(root)
                try:
                    self.assertEqual(store.get("legacy")["project_id"], "legacy")
                    self.assertEqual(store.get_project("legacy")["name"], "旧项目")
                    self.assertEqual(store.get_project("legacy")["updated_at"], "2026-11-01")
                    self.assertEqual(len(store.list_projects()), 1)
                    self.assertEqual(store.list_projects(archived=True)[0]["id"], "archived")
                    self.assertEqual(store.get("chat")["project_id"], "")
                    self.assertEqual(store.messages("legacy")[0]["content"], "原有消息")
                    store.restore("archived")
                    self.assertEqual(store.get_project("archived")["archived"], 0)
                    with store.db:
                        store.db.execute("UPDATE projects SET archived=1 WHERE id='archived'")
                finally:
                    store.close()
            with open_agent("writing", session="legacy", project="legacy", model=OfflineModel(),
                            data_root=root) as (agent, config):
                self.assertEqual(json.loads(config["configurable"]["thread_id"]), ["writing", "legacy", "legacy"])
                self.assertIn("原有 checkpoint", [m.content for m in agent.get_state(config).values["messages"]])
            self.assertTrue((review.files_root / "probe.txt").exists())
            self.assertIsNotNone(review.run_payload(run))

    def test_project_workspace_validation_and_rebinding(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ConversationStore(root / "data")
            try:
                with self.assertRaises(ValueError):
                    store.create_project(workspace_path=Path(root.anchor))
                with self.assertRaises(ValueError):
                    store.create_project(workspace_path=root / "missing")
                with self.assertRaises(ValueError):
                    store.create("writing", project_id="missing")
                project = store.create_project()
                first = store.create("writing", project_id=project["id"])
                second = store.create("writing", project_id=project["id"])
                store.set_project_workspace(project["id"], root)
                for key in (first, second):
                    self.assertEqual(store.workspace_dir(key), root.resolve())
                    self.assertEqual(Path(store.get(key)["workspace_path"]), root.resolve())
                self.assertEqual(store.create_project(workspace_path=root)["id"], project["id"])
                other = store.create_project()
                with self.assertRaises(ValueError):
                    store.set_project_workspace(other["id"], root)
                chat = store.create("chat", project_id=project["id"])
                self.assertEqual(store.get(chat)["project_id"], "")
                self.assertIsNone(store.workspace_dir(chat))
            finally:
                store.close()


class MarkdownAndWorkspaceWebEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def _wait_ms(self, ms: int):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def _until(self, predicate, timeout_ms: int = 8000):
        step = 40
        elapsed = 0
        while elapsed < timeout_ms:
            if predicate():
                return
            self._wait_ms(step)
            elapsed += step
        raise AssertionError("Condition timed out")

    def _js(self, win: ConversationWindow, code: str):
        box = {}
        loop = QEventLoop()

        def cb(value):
            box["value"] = value
            loop.quit()

        win.view.page().runJavaScript(code, cb)
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(8000)
        loop.exec()
        timer.stop()
        self.assertIn("value", box, "WebEngine JavaScript callback timed out")
        return box.get("value")

    def test_project_review_cache_attachment_scope_polling_and_rebind(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            owner = QObject()
            bridge = ConversationBridge(owner, root=root / "data")
            review = bridge.review_bridge = ReviewBridge(bridge, owner)
            try:
                bridge.switchMode("writing")
                bridge.newConversation()
                first, project = bridge.active["writing"], bridge.active_project
                bridge.newConversation()
                second = bridge.active["writing"]
                self.assertEqual(bridge.active_project, project)
                source = root / "notes.md"
                source.write_text("session one", encoding="utf-8")
                bridge.store.add_attachment(first, source)
                one = review.prepare_attachments(project, bridge.store.attachments(first))
                source.write_text("session two", encoding="utf-8")
                bridge.store.add_attachment(second, source)
                two = review.prepare_attachments(project, bridge.store.attachments(second))
                store = review.store(project)
                self.assertIs(store, review.store(project))
                self.assertEqual((store.files_root / one[0]["path"].lstrip("/")).read_text(), "session one")
                self.assertEqual((store.files_root / two[0]["path"].lstrip("/")).read_text(), "session two")
                self.assertFalse(review.timer.isActive())
                with patch.object(store, "scan_run", side_effect=lambda *_: review._poll()) as scan:
                    review._poll()
                    scan.assert_not_called()
                    review.begin_request(project)
                    self.assertEqual(review.timer.interval(), 1500)
                    self.assertTrue(review.timer.isActive())
                    review._poll()
                    self.assertEqual(scan.call_count, 1)
                    self.assertFalse(review._polling)
                review.finish_request(project)
                self.assertFalse(review.timer.isActive())
                folder = root / "bound"
                folder.mkdir()
                bridge.folder_picker = lambda *_: str(folder)
                self.assertTrue(json.loads(bridge.bindProjectFolder())["ok"])
                self.assertEqual(review.store(project).files_root, folder)
                self.assertIsNot(review.store(project), store)
                bridge.delete(first)
                bridge.delete(second)
                self.assertEqual(review.project(), project)
                self.assertTrue(json.loads(review.workspaceTree())["ok"])
                bridge.addFiles([source])
                self.assertEqual(bridge.store.get(bridge.active["writing"])["project_id"], project)
                existing = bridge.active["writing"]
                self.assertTrue(json.loads(bridge.openProjectFolder())["ok"])
                self.assertEqual(bridge.active["writing"], existing)
                self.assertEqual(len(bridge.store.list_projects()), 1)
            finally:
                review.timer.stop()
                bridge.store.close()
                owner.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_review_poll_is_silent_until_files_or_notices_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner = QObject()
            bridge = ConversationBridge(owner, root=Path(tmp))
            review = bridge.review_bridge = ReviewBridge(bridge, owner)
            try:
                bridge.switchMode("writing")
                bridge.newConversation()
                project = bridge.active_project
                store = review.store(project)
                target = store.files_root / "paper.txt"
                target.write_text("original", encoding="utf-8")
                review.begin_request(project)
                events = []
                review.changed.connect(lambda: events.append(True))
                review._poll()
                review._poll()
                self.assertEqual(events, [])
                target.write_text("changed content", encoding="utf-8")
                review._poll()
                self.assertEqual(len(events), 1)
                review._poll()
                self.assertEqual(len(events), 1)
                added = store.files_root / "new.txt"
                added.write_text("new", encoding="utf-8")
                review._poll()
                self.assertEqual(len(events), 2)
                added.unlink()
                review._poll()
                self.assertEqual(len(events), 3)
                with patch("fireflyccw.review.store.MAX_FILE_BYTES", 1):
                    review._poll()
                    self.assertEqual(len(events), 4)
                    self.assertIn("不影响继续写作", review.notices[project])
                    review._poll()
                    self.assertEqual(len(events), 4)
                with patch.object(store, "scan_run", side_effect=OSError("暂时不可读")):
                    review._poll()
                    self.assertEqual(len(events), 5)
                    review._poll()
                    self.assertEqual(len(events), 5)
                review.finish_request(project)
                self.assertIn("不影响继续写作", review.notices[project])
            finally:
                review.timer.stop()
                bridge.store.close()
                owner.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_send_from_empty_archive_exits_archive_and_snapshot_limits_do_not_block_writing(self):
        for mode in ("chat", "writing"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                owner = QObject()
                bridge = ConversationBridge(owner, root=Path(tmp), model_factory=lambda _: OfflineModel())
                review = bridge.review_bridge = ReviewBridge(bridge, owner)
                try:
                    bridge.switchMode(mode)
                    bridge.showArchived(True)
                    self.assertIsNone(bridge.active[mode])
                    if mode == "writing":
                        project = bridge.store.create_project()
                        bridge.active_project = project["id"]
                        store = review.store(project["id"])
                        (store.files_root / "a-large.txt").write_text("x" * 100)
                        (store.files_root / "b-small.txt").write_text("small")
                        (store.files_root / "c-extra.txt").write_text("extra")
                    with patch("fireflyccw.review.store.MAX_FILE_BYTES", 20), \
                            patch("fireflyccw.review.store.MAX_SNAPSHOT_FILES", 1):
                        bridge.send("归档视图中继续对话")
                        self.assertFalse(bridge.show_archived)
                        key = bridge.active[mode]
                        self.assertIsNotNone(key)
                        self._until(lambda: bridge.worker is None)
                        self.assertEqual(bridge.payload()["active"], key)
                        messages = bridge.store.messages(key)
                        self.assertEqual(messages[0]["status"], "sent")
                        self.assertEqual(messages[-1]["content"], "offline-ok")
                        if mode == "writing":
                            self.assertTrue(store.snapshot_truncated)
                            self.assertIn("不影响继续写作", review.notices[project["id"]])
                            self.assertEqual(bridge.store.get(key)["project_id"], project["id"])
                finally:
                    if bridge.worker:
                        self._until(lambda: bridge.worker is None)
                    review.timer.stop()
                    bridge.store.close()
                    owner.deleteLater()
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_sidebar_missing_workspace_remove_focus_and_busy_empty_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "missing"
            folder.mkdir()
            win = ConversationWindow(root=root / "data", model_factory=lambda _: OfflineModel(),
                                     settings_path=root / ".env", settings_environ={})
            try:
                win.show()
                self._until(lambda: bool(self._js(win, "Boolean(window.fireflyUIState)")))
                project = win.bridge.store.create_project(workspace_path=folder)
                folder.rmdir()
                win.bridge.selectProject(project["id"])
                self._until(lambda: self._js(win, "Boolean(document.querySelector('.missing-workspace'))"))
                self.assertIn("（本地目录不存在）", self._js(win, "document.querySelector('.project-name').title"))
                self.assertFalse(folder.exists())
                self._js(win, "document.getElementById('input').focus()")
                self.assertEqual(self._js(win, "getComputedStyle(document.querySelector('.project-remove')).opacity"), "0")
                self.assertEqual(self._js(win, "document.querySelector('.project-remove').getBoundingClientRect().width"), 0)
                self._js(win, "document.querySelector('.project-name').focus()")
                self.assertEqual(self._js(win, "getComputedStyle(document.querySelector('.project-remove')).opacity"), "1")
                key = win.bridge.store.create("chat")
                win.bridge.busy_id = key
                win.bridge.publish()
                self._until(lambda: self._js(win, "document.querySelector('.project-empty').disabled"))
                self.assertTrue(self._js(win, "document.querySelector('.project-actions button').disabled"))
                self._js(win, "document.querySelector('.project-empty').click()")
                self.assertEqual(win.bridge.store.list_project_conversations(project["id"]), [])
                win.bridge.busy_id = None
            finally:
                win.shutdown()
                win.close()
                win.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()

    def test_project_sidebar_sessions_archive_empty_project_and_shared_panels(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            win = ConversationWindow(root=root / "data", model_factory=lambda mode: OfflineModel(),
                                     settings_path=root / ".env", settings_environ={})
            try:
                win.show()
                self._until(lambda: bool(self._js(win, "Boolean(window.fireflyUIState)")))
                result = json.loads(win.bridge.createProjectFolder(str(root), "Paper", True))
                project = result["project_id"]
                first = win.bridge.active["writing"]
                win.bridge.send("第一会话的提纲")
                self._until(lambda: win.bridge.worker is None)
                self._until(lambda: self._js(win, "document.querySelectorAll('.project-group').length") == 1)
                self.assertEqual(self._js(win, "document.querySelector('.project-name span').textContent"), "Paper")
                self.assertEqual(self._js(win, "document.querySelector('#new span').textContent"), "新会话")
                self.assertEqual(self._js(win, "document.querySelector('.project-name').title"), str(root / "Paper"))
                self._js(win, "document.querySelector('.project-actions button').click()")
                self._until(lambda: win.bridge.active["writing"] != first)
                second = win.bridge.active["writing"]
                self._until(lambda: self._js(win, "document.querySelectorAll('.project-sessions .history-item').length") == 2)
                win.bridge.send("第二会话的文献整理")
                self._until(lambda: win.bridge.worker is None)
                self.assertEqual(win.bridge.store.get(second)["project_id"], project)
                self.assertEqual(win.bridge.store.messages(second)[0]["content"], "第二会话的文献整理")
                for key, text in ((first, "第一会话的提纲"), (second, "第二会话的文献整理")):
                    with open_agent("writing", session=key, project=project, model=OfflineModel(),
                                    data_root=root / "data", workspace_dir=root / "Paper") as (agent, config):
                        human = [m.content for m in agent.get_state(config).values["messages"] if m.type == "human"]
                        self.assertEqual(human, [text])
                self._js(win, "window.workspaceUI.setOpen(true, false)")
                self._until(lambda: self._js(win, "Boolean(document.querySelector('#explorer-tree [data-path=\"drafts\"]'))"))
                self._js(win, "document.querySelector('#explorer-tree [data-path=\"drafts\"]').click()")
                collapsed = self._js(win, "document.querySelector('#explorer-tree [data-path=\"drafts\"] .explorer-chevron path').getAttribute('d')")
                self._js(win, f"document.querySelector('[data-conversation-id=\"{first}\"] .history-title').click()")
                self._until(lambda: win.bridge.active["writing"] == first)
                self.assertFalse(self._js(win, "document.getElementById('workspace-explorer').hidden"))
                self.assertEqual(self._js(win, "document.querySelector('#explorer-tree [data-path=\"drafts\"] .explorer-chevron path').getAttribute('d')"), collapsed)
                self.assertEqual(win.review.project(), project)
                self.assertIs(win.review.store(project), win.review.store(project))
                self._js(win, "document.querySelector('.project-expand').click()")
                self.assertTrue(self._js(win, "document.querySelector('.project-sessions').hidden"))
                self._js(win, "document.querySelector('.project-expand').click()")
                self._js(win, f"document.querySelector('[data-conversation-id=\"{first}\"] .history-action[aria-label=\"归档\"]').click()")
                self._until(lambda: bool(win.bridge.store.get(first)["archived"]))
                self._js(win, "document.getElementById('config').click()")
                self._until(lambda: self._js(win, "document.getElementById('settings-dialog').open"))
                self._js(win, "document.querySelector('[data-settings-section=\"writing\"]').click()")
                self._until(lambda: self._js(win, "document.getElementById('writing-archived-count').textContent") == "1")
                self._js(win, "document.querySelector('#writing-archived-drawer > summary').click()")
                self.assertTrue(self._js(win, "document.getElementById('writing-archived-drawer').open"))
                self.assertEqual(
                    self._js(win, "document.querySelector('#writing-archived-list .archived-item').dataset.conversationId"),
                    first,
                )
                self.assertEqual(self._js(win, "document.querySelector('#writing-archived-list .archived-item-project').textContent"), "Paper")
                self.assertFalse(win.bridge.show_archived)
                self._js(win, "document.querySelector('#writing-archived-list .history-action[aria-label=\"恢复\"]').click()")
                self._until(lambda: not win.bridge.store.get(first)["archived"])
                self._until(lambda: self._js(win, "document.getElementById('writing-archived-count').textContent") == "0")
                self._js(win, "document.getElementById('settings-close').click()")
                self._until(lambda: self._js(win, "document.querySelectorAll('.project-sessions .history-item').length") == 2)

                empty = win.bridge.store.create_project(name="Empty")
                win.bridge.selectProject(empty["id"])
                self.assertIsNone(win.bridge.active["writing"])
                self.assertIsNotNone(win.bridge.payload()["workspace"])
                self._until(lambda: self._js(win, "Boolean(document.querySelector('.project-group.active .project-empty'))"))
                self._js(win, "document.getElementById('input').value = '仅属于空项目的草稿'")
                win.bridge.selectProject(project)
                self._until(lambda: self._js(win, "window.fireflyUIState.active_project") == project)
                self.assertEqual(self._js(win, "document.getElementById('input').value"), "")
                win.bridge.selectProject(empty["id"])
                self._until(lambda: self._js(win, "window.fireflyUIState.active_project") == empty["id"])
                self.assertEqual(self._js(win, "document.getElementById('input').value"), "仅属于空项目的草稿")
                self._js(win, "document.querySelector('.project-group.active .project-empty').click()")
                self._until(lambda: win.bridge.active["writing"] is not None)
                empty_session = win.bridge.active["writing"]
                win.bridge.delete(empty_session)
                self.assertIsNone(win.bridge.active["writing"])
                self.assertEqual(win.bridge.active_project, empty["id"])
                win.bridge.send("删除最后一条后继续")
                self._until(lambda: win.bridge.worker is None)
                self.assertEqual(win.bridge.store.get(win.bridge.active["writing"])["project_id"], empty["id"])
                self.assertIsNotNone(win.review.store(empty["id"]).latest_run())
                win.bridge.selectProject(project)
                win.bridge.busy_id = first
                win.bridge.deleteProject(project)
                self.assertIn("正在执行", win.bridge.notice)
                self.assertEqual(win.bridge.store.get_project(project)["name"], "Paper")
                win.bridge.busy_id = None
                win.bridge.publish()
                self._until(lambda: not self._js(win, "document.querySelector('.project-group.active .project-actions button:last-child').disabled"))
                self._js(win, "window.confirm = text => {window.deletePrompt = text; return true;}; document.querySelector('.project-group.active .project-actions button:last-child').click()")
                self._until(lambda: not win.bridge.store.find_project_by_workspace(root / "Paper"))
                self.assertIn("不会删除本地文件夹", self._js(win, "window.deletePrompt"))
                self.assertTrue((root / "Paper" / "outline.md").exists())
                win.bridge.switchMode("chat")
                win.bridge.newConversation()
                self._until(lambda: self._js(win, "document.querySelectorAll('.project-group').length") == 0)
                self.assertEqual(self._js(win, "document.querySelector('#new span').textContent"), "新对话")
            finally:
                if win.bridge.worker:
                    self._until(lambda: win.bridge.worker is None)
                win.shutdown()
                win.close()
                win.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()

    def test_markdown_rendering_and_writing_project_folder_ui(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            data_root = base / "data"
            projects_parent = base / "Projects"
            projects_parent.mkdir()

            win = ConversationWindow(
                root=data_root,
                model_factory=lambda mode: OfflineModel(),
                settings_path=data_root / ".env",
                settings_environ={},
            )
            try:
                win.resize(1220, 780)
                win.show()
                self._until(lambda: bool(self._js(win, "Boolean(window.fireflyUIState)")))

                # 1. Create a real project folder via bridge
                result = json.loads(win.bridge.createProjectFolder(str(projects_parent), "AcademicPaper", True))
                self.assertTrue(result["ok"], result)
                project_dir = projects_parent / "AcademicPaper"
                self.assertTrue((project_dir / "outline.md").is_file())
                self.assertTrue((project_dir / "notes").is_dir())
                self.assertTrue((project_dir / "drafts").is_dir())

                # Append a rich Markdown assistant reply (matching user screenshot + extra syntax)
                sample_md = (
                    "我是 FireFlyCCW 写作模式里的学术写作助理，可以帮你把论文推进到可修改初稿。\n\n"
                    "- **读文献**：根据你提供的材料，梳理研究问题、方法与局限。\n"
                    "- **搭框架**：把研究想法整理成提纲，含 ***重点论证*** 与 `outline.md`。\n"
                    "- **改稿件**：检查逻辑衔接，不编造引用。\n\n"
                    "> 提示：可以直接在右侧项目文件树中新建或点击文档。\n\n"
                    "安全测试：<b>不要解析原始HTML</b> 以及 [恶意链接](javascript:alert(1)) 和 [安全链接](https://example.com)。\n"
                )
                math_md = (
                    "**先 Top-down 从逆境/健康宿主根际收窄候选池 $\\rightarrow$ 利用 GEM 代谢网络折叠冗余（构建 MinCom） $\\rightarrow$ 结合 kChip 微流控或二元关联测试筛选稳态配比**\n\n"
                    "$\\text{Na}^+/\\text{Cl}^-$ 吸收，$\\alpha, \\beta, p < 0.01, R^2 = 0.94$；"
                    "$\\frac{a}{b} + \\sqrt[n]{x}$、$x_i^2$、$\\alpha + x^2$、$25^\\circ\\text{C}$、$10^{-3}$、$3.5 \\pm 0.2$、"
                    "$\\hat{x} + \\tilde{y} + \\underline{z}$、$\\sqrt[3]{x}$、$\\left\\{a\\right\\}$、$\\ce{CO2}$、$\\ce{SO4^{2-}}$、"
                    "\\(\\sum_{i=1}^{n} x_i\\)。\n\n"
                    "\\[\\begin{cases}x^2 & x > 0 \\\\ 0 & x \\le 0\\end{cases}\\]\n\n"
                    "$$\\begin{pmatrix}a & b \\\\ c & d\\end{pmatrix}$$\n\n"
                    "货币价格从 $100 涨到 $200，温度为 \\$5.50；代码 `$\\rightarrow$`。\n\n"
                    "```text\n$\\rightarrow$\n```\n\n"
                    "安全公式：$\\text{<img src=x onerror=alert(1)>}$。\n"
                )
                key = win.bridge.active["writing"]
                win.bridge.store.append(key, "user", "你能做什么？")
                win.bridge.store.append(key, "assistant", sample_md)
                win.bridge.store.append(key, "assistant", math_md)
                win.bridge.publish()

                self._until(lambda: bool(self._js(
                    win, "document.querySelectorAll('.message.assistant .md-content strong').length >= 4"
                )))

                # Verify Markdown DOM structure & zero raw asterisks & strict HTML safety
                self.assertEqual(self._js(win, "document.querySelectorAll('.message-text b').length"), 0)
                self.assertEqual(self._js(win, "document.querySelectorAll('.message.assistant .md-ul li').length"), 3)
                self.assertGreaterEqual(self._js(win, "document.querySelectorAll('.message.assistant .md-inline-code').length"), 1)
                self.assertEqual(self._js(win, "document.querySelectorAll('.message.assistant .md-quote').length"), 1)
                self.assertEqual(self._js(win, "document.querySelectorAll('.message.assistant a.md-link').length"), 1)
                rendered_text = self._js(win, "document.querySelector('.message.assistant .message-text').textContent")
                self.assertNotIn("**读文献**", rendered_text)
                self.assertNotIn("***重点论证***", rendered_text)
                self.assertIn("读文献", rendered_text)
                self.assertIn("<b>不要解析原始HTML</b>", rendered_text)
                self._until(lambda: self._js(win, "document.querySelectorAll('.message.assistant .md-math').length >= 7"))
                math_text = self._js(win, "document.querySelectorAll('.message.assistant .md-math, .message.assistant .md-math-block')[1].textContent")
                strong_math = self._js(win, "document.querySelector('.message.assistant strong .md-math')?.textContent || ''")
                all_math_text = self._js(win, "[...document.querySelectorAll('.message.assistant .md-content')].find(el => el.querySelector('.md-math'))?.textContent || ''")
                self.assertIn("→", strong_math)
                self.assertIn("Na", all_math_text)
                self.assertIn("Cl", all_math_text)
                self.assertIn("α", all_math_text)
                self.assertIn("√", all_math_text)
                self.assertIn("a", all_math_text)
                self.assertNotIn("$\\rightarrow$", strong_math)
                self.assertNotIn("\\text", all_math_text)
                self.assertNotIn("\\ce", all_math_text)
                self.assertEqual(self._js(win, "(() => { const m = [...document.querySelectorAll('.message.assistant .md-math')].find(el => el.getAttribute('aria-label') === '\\\\text{Na}^+/\\\\text{Cl}^-'); const r = m ? [...m.querySelectorAll('.md-math-roman')] : []; return Boolean(r[0]?.querySelector('sup')?.textContent === '+' && r[1]?.querySelector('sup')?.textContent === '−'); })()"), True)
                self.assertEqual(self._js(win, "(() => { const m = [...document.querySelectorAll('.message.assistant .md-math')].find(el => el.getAttribute('aria-label') === '\\\\alpha + x^2'); const sup = m?.querySelector('sup'); return Boolean(sup && sup.parentElement.textContent.startsWith('x')); })()"), True)
                self.assertEqual(self._js(win, "(() => { const m = [...document.querySelectorAll('.message.assistant .md-math')].find(el => el.getAttribute('aria-label') === 'x_i^2'); return Boolean(m?.querySelector('sub')?.textContent === 'i' && m?.querySelector('sup')?.textContent === '2'); })()"), True)
                for label, expected in (
                    (r"25^\circ\text{C}", "°C"),
                    (r"10^{-3}", "−3"),
                    (r"3.5 \pm 0.2", "±"),
                    (r"\hat{x} + \tilde{y} + \underline{z}", "^x + ~y + z"),
                    (r"\left\{a\right\}", "{a}"),
                    (r"\ce{SO4^{2-}}", "SO42−"),
                ):
                    self.assertIn(expected, self._js(win, f"([...document.querySelectorAll('.message.assistant .md-math')].find(el => el.getAttribute('aria-label') === {label!r})?.textContent || '')"))
                self.assertEqual(self._js(win, "(() => { const m = [...document.querySelectorAll('.message.assistant .md-math')].find(el => el.getAttribute('aria-label') === '\\\\ce{SO4^{2-}}'); return Boolean(m?.querySelector('sub')?.textContent === '4' && m?.querySelector('sup')?.textContent === '2−'); })()"), True)
                self.assertEqual(self._js(win, "(() => { const m = [...document.querySelectorAll('.message.assistant .md-math')].find(el => el.getAttribute('aria-label') === '\\\\sqrt[3]{x}'); return m?.textContent.startsWith('3√'); })()"), True)
                self.assertEqual(self._js(win, "getComputedStyle(document.querySelector('.message.assistant .md-math-rows')).flexDirection"), "column")
                self.assertGreaterEqual(self._js(win, "document.querySelectorAll('.message.assistant .md-math-matrix .md-math-rows').length"), 2)
                self.assertEqual(self._js(win, "[...document.querySelectorAll('.message.assistant .md-math-block')].every(el => !/[{}^_]/.test(el.textContent))"), True)
                self.assertEqual(self._js(win, "document.querySelectorAll('.message.assistant .md-math-block').length"), 2)
                self.assertEqual(self._js(win, "document.querySelectorAll('.message.assistant .md-math img').length"), 0)
                self.assertEqual(self._js(win, "[...document.querySelectorAll('.message.assistant .md-inline-code')].some(el => el.textContent === '$\\\\rightarrow$')"), True)
                self.assertEqual(self._js(win, "[...document.querySelectorAll('.message.assistant pre code')].some(el => el.textContent === '$\\\\rightarrow$')"), True)
                currency = self._js(win, "[...document.querySelectorAll('.message.assistant .md-p')].find(el => el.textContent.includes('价格从'))?.querySelectorAll('.md-math').length || 0")
                self.assertEqual(currency, 0)

                # Verify workspace explorer opens and lists outline.md / notes / drafts
                self._js(win, "window.workspaceUI.setOpen(true, false)")
                self._until(lambda: bool(self._js(
                    win, "document.querySelectorAll('#explorer-tree .explorer-item').length >= 3"
                )))
                self.assertEqual(self._js(win, "document.getElementById('explorer-title').textContent"), "AcademicPaper")
                explorer_paths = json.loads(self._js(
                    win, "JSON.stringify([...document.querySelectorAll('#explorer-tree .explorer-item')].map(el => el.dataset.path))"
                ))
                self.assertIn("outline.md", explorer_paths)
                self.assertIn("notes", explorer_paths)
                self.assertIn("drafts", explorer_paths)
                with patch("fireflyccw.review.store.MAX_DIR_ENTRIES", 1):
                    self._js(win, "window.workspaceUI.refresh()")
                    self._until(lambda: "已显示前 1 项" in (self._js(win, "document.querySelector('#explorer-tree .explorer-note')?.textContent") or ""))
                self._js(win, "window.workspaceUI.refresh()")
                self._until(lambda: self._js(win, "Boolean(document.querySelector('#explorer-tree [data-path=\"outline.md\"]'))"))

                # Clicking outline.md opens the preview pane
                self._js(win, "document.querySelector('#explorer-tree [data-path=\"outline.md\"]').click()")
                self._until(lambda: self._js(win, "document.getElementById('review-title').textContent") == "outline.md")
                self._until(lambda: "研究问题" in (self._js(win, "document.getElementById('review-source').textContent") or ""))
            finally:
                win.shutdown()
                win.close()
                win.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
