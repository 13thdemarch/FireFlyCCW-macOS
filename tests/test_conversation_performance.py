"""Operation-count and persistence regressions for package A."""

import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QImageReader
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.store import ConversationStore
from fireflyccw.conversation.window import ConversationBridge
from fireflyccw.conversation.thumbnails import _thumbnail, attachment_preview


class CountedList(list):
    visits = 0

    def __iter__(self):
        for item in super().__iter__():
            self.visits += 1
            yield item


class ConversationPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def test_message_index_wal_reader_delete_and_windows_close(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            store = ConversationStore(root)
            reader = None
            try:
                key = store.create("chat")
                other = store.create("chat")
                store.append(key, "user", "keep until delete")
                store.append(other, "assistant", "other")
                self.assertTrue(store.messages(key)[0]["created_at"])
                self.assertEqual(store.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(store.db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                plans = [row["detail"] for row in store.db.execute(
                    "EXPLAIN QUERY PLAN SELECT id,role,content,status,thinking_json,review_json "
                    "FROM messages WHERE conversation_id=? ORDER BY id", (key,))]
                self.assertTrue(any("messages_conversation_id" in plan for plan in plans), plans)
                self.assertFalse(any("TEMP B-TREE" in plan for plan in plans), plans)
                reader = sqlite3.connect(root / "conversations.sqlite")
                reader.execute("BEGIN")
                self.assertEqual(reader.execute("SELECT count(*) FROM messages").fetchone()[0], 2)
                store.delete(key)
                self.assertEqual(store.messages(key), [])
                self.assertEqual(reader.execute("SELECT count(*) FROM messages").fetchone()[0], 2)
                reader.rollback()
                self.assertEqual(reader.execute("SELECT count(*) FROM messages").fetchone()[0], 1)
            finally:
                if reader is not None:
                    reader.close()
                store.close()
            reopened = ConversationStore(root)
            try:
                self.assertEqual(reopened.messages(other)[0]["content"], "other")
            finally:
                reopened.close()
            # Windows refuses unlink while SQLite still owns the database handle.
            (root / "conversations.sqlite").unlink()
            self.assertFalse((root / "conversations.sqlite-wal").exists())
            self.assertFalse((root / "conversations.sqlite-shm").exists())

    def test_payload_grouping_is_linear_and_preserves_attachment_order(self):
        with TemporaryDirectory() as directory:
            bridge = ConversationBridge(None, root=Path(directory))
            try:
                bridge.mode, bridge.active_project, bridge.active["writing"] = "writing", "p0", "c0"
                conversations = CountedList(
                    {"id": f"c{i}", "project_id": f"p{i // 10}"} for i in range(1000))
                projects = [{"id": f"p{i}"} for i in range(100)]
                messages = [{"id": i, "content": str(i)} for i in range(100)]
                attachments = CountedList(
                    {"id": f"a{i}", "mime": "text/plain", "message_id": i % 100}
                    for i in range(400))
                attachments.append({"id": "draft", "mime": "text/plain", "message_id": None})
                with (
                    patch.object(bridge.store, "list", side_effect=lambda **kw: [] if kw.get("archived") else conversations),
                    patch.object(bridge.store, "list_projects", return_value=projects),
                    patch.object(bridge.store, "project_workspace_dir", return_value=None),
                    patch.object(bridge.store, "messages", return_value=messages),
                    patch.object(bridge.store, "attachments", return_value=attachments),
                    patch("fireflyccw.conversation.window.read_context", return_value={}),
                ):
                    payload = bridge.payload()
                self.assertLessEqual(conversations.visits, 4 * len(conversations))
                self.assertLessEqual(attachments.visits, 3 * len(attachments))
                self.assertEqual([p["conversation_count"] for p in payload["projects"]], [10] * 100)
                self.assertEqual([a["id"] for a in payload["messages"][7]["attachments"]],
                                 ["a7", "a107", "a207", "a307"])
                self.assertEqual(payload["attachments"], [
                    {"id": "draft", "mime": "text/plain", "message_id": None, "preview": ""}])
            finally:
                bridge.stop_memory()
                bridge.store.close()

    def test_payload_context_cache_tracks_messages_and_checkpoint_wal(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bridge = ConversationBridge(None, root=root)
            try:
                bridge.mode = "chat"
                bridge.active["chat"] = "c0"
                read = patch("fireflyccw.conversation.window.read_context", return_value={"used": 1}).start()
                self.addCleanup(patch.stopall)
                messages = [{"id": 1}]
                with (
                    patch.object(
                        bridge.store, "list",
                        side_effect=lambda **kw: [] if kw.get("archived") else [
                            {"id": "c0", "mode": "chat", "title": "chat"}
                        ],
                    ),
                    patch.object(bridge.store, "attachments", return_value=[]),
                    patch.object(bridge.store, "messages", side_effect=lambda key: messages),
                ):
                    bridge.payload()
                    bridge.payload()
                    self.assertEqual(read.call_count, 1)
                    messages.append({"id": 2})
                    bridge.payload()
                    self.assertEqual(read.call_count, 2)
                    checkpoint = root / "chat" / "c0" / "checkpoints.sqlite-wal"
                    checkpoint.parent.mkdir(parents=True, exist_ok=True)
                    checkpoint.write_bytes(b"wal")
                    bridge.payload()
                    self.assertEqual(read.call_count, 3)
            finally:
                bridge.stop_memory()
                bridge.store.close()

    def test_attachment_preview_reuses_same_file_signature(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "image.png"
            image = QImage(8, 8, QImage.Format.Format_RGB32)
            image.fill(QColor("red"))
            self.assertTrue(image.save(str(path), "PNG"))
            _thumbnail.cache_clear()
            with patch(
                "fireflyccw.conversation.thumbnails.QImageReader",
                side_effect=QImageReader,
            ) as reader:
                self.assertTrue(attachment_preview(folder, path.name))
                self.assertTrue(attachment_preview(folder, path.name))
                self.assertEqual(reader.call_count, 1)
