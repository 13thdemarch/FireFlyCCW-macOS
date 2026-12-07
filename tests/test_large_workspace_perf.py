"""Regression checks for lazy workspace browsing and worker-side review snapshots."""

import json
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

from langchain_core.messages import AIMessageChunk
from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.window import ConversationBridge
from fireflyccw.review.bridge import ReviewBridge
from fireflyccw.review.store import MAX_DIR_ENTRIES, ReviewStore
from fireflyccw.smoke import OfflineModel


class LargeWorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        temporary = TemporaryDirectory(prefix="firefly-large-workspace-")
        cls.addClassCleanup(temporary.cleanup)
        cls.large_workspace = Path(temporary.name).resolve()
        cls.folders = [f"dir_{index:02d}" for index in range(20)]
        extensions = (".pdf", ".png", ".md", ".txt")
        cls.files = [f"item_{index:03d}{extensions[index % 4]}" for index in range(200)]
        for folder in cls.folders:
            directory = cls.large_workspace / folder
            directory.mkdir()
            for name in cls.files:
                (directory / name).write_bytes(b"fixture\n")
        (cls.large_workspace / "root.md").write_bytes(b"root\n")

    def setUp(self):
        temporary = TemporaryDirectory(prefix="firefly-workspace-perf-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()

    def make_bridge(self):
        bridge = ConversationBridge(
            None,
            root=self.root / "data",
            model_factory=lambda mode: OfflineModel(),
        )
        key = bridge.store.create("writing", workspace_path=self.large_workspace)
        bridge.mode = "writing"
        bridge.active["writing"] = key
        bridge.active_project = bridge.store.get(key)["project_id"]
        bridge.review_bridge = ReviewBridge(bridge, bridge)
        def cleanup():
            bridge.review_bridge.timer.stop()
            bridge.stop_memory()
            bridge.store.close()
        self.addCleanup(cleanup)
        return bridge, key

    def wait_for(self, predicate, description, timeout_ms=5000):
        loop = QEventLoop()
        poll = QTimer(loop)
        poll.timeout.connect(lambda: loop.quit() if predicate() else None)
        timeout = QTimer(loop)
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        poll.start(5)
        timeout.start(timeout_ms)
        loop.exec()
        self.assertTrue(predicate(), f"Timed out waiting for {description}")

    def test_large_directory_reads_only_direct_children_and_preserves_bridge_protocol(self):
        bridge, _ = self.make_bridge()
        project = bridge.active_project
        review = bridge.review_bridge
        store = review.store(project)

        for parent, expected in (("", self.folders + ["root.md"]),
                                 ("dir_00", [f"dir_00/{name}" for name in self.files])):
            with self.subTest(parent=parent):
                started = perf_counter()
                entries, truncated = store.list_dir(parent)
                elapsed = perf_counter() - started
                self.assertLess(elapsed, 0.2, f"list_dir({parent!r}) took {elapsed:.3f}s")
                self.assertIs(truncated, False)
                self.assertCountEqual([entry["path"] for entry in entries], expected)
                self.assertTrue(all(entry["parent"] == parent for entry in entries))

        root_entries, _ = store.list_dir("")
        payload = json.loads(review.listDirectory(""))
        self.assertEqual(payload, {
            "ok": True, "project": project, "parent": "",
            "root_path": str(self.large_workspace), "root_name": self.large_workspace.name,
            "is_custom": True, "entries": root_entries, "truncated": False, "change_map": {},
        })
        self.assertIn({
            "path": "root.md", "name": "root.md", "parent": "", "depth": 0,
            "kind": "file", "supported": True, "suffix": ".md", "size": 5,
        }, payload["entries"])

    def test_directory_paths_reject_escape_absolute_ignored_and_hidden(self):
        store = ReviewStore(self.root / "data", "review-test", files_root=self.workspace)
        outside = self.root / "outside"
        outside.mkdir()
        for name in ("visible", "skills", ".hidden"):
            (self.workspace / name).mkdir()
        for path in ("../outside", str(self.workspace / "visible"), "skills", ".hidden"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                store.list_dir(path)
        entries, _ = store.list_dir("")
        self.assertEqual([entry["path"] for entry in entries], ["visible"])

    def test_directory_paths_reject_links_to_external_directories(self):
        store = ReviewStore(self.root / "data", "review-test", files_root=self.workspace)
        (self.workspace / "visible").mkdir()
        target = self.root / "outside"
        (target / "nested").mkdir(parents=True)
        alias = self.workspace / "alias"
        try:
            alias.symlink_to(target, target_is_directory=True)
        except (NotImplementedError, OSError) as error:
            if (not isinstance(error, (NotImplementedError, PermissionError))
                    and getattr(error, "winerror", None) != 1314):
                raise
            if sys.platform != "win32":
                self.skipTest(f"Directory symlinks unavailable: {error}")
            from _winapi import CreateJunction

            CreateJunction(str(target), str(alias))
            self.addCleanup(alias.rmdir)

        for path in ("alias", "alias/nested"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                store.list_dir(path)
        entries, _ = store.list_dir("")
        self.assertEqual([entry["path"] for entry in entries], ["visible"])

    def test_directory_cap_and_order_are_deterministic(self):
        self.assertEqual(MAX_DIR_ENTRIES, 400)
        store = ReviewStore(self.root / "data", "review-test", files_root=self.workspace)
        names = [f"file_{index:03d}.txt" for index in range(MAX_DIR_ENTRIES + 1)]
        for name in reversed(names[1:]):
            (self.workspace / name).touch()
        entries, truncated = store.list_dir("")
        self.assertIs(truncated, False)
        self.assertEqual([entry["name"] for entry in entries], names[1:])

        (self.workspace / names[0]).touch()
        entries, truncated = store.list_dir("")
        self.assertIs(truncated, True)
        self.assertEqual([entry["name"] for entry in entries], names[:-1])

    def test_writing_request_runs_review_off_gui_and_persists_real_edit(self):
        bridge, key = self.make_bridge()
        review = bridge.review_bridge
        store = review.store(bridge.active_project)
        draft = self.large_workspace / "root.md"
        original = draft.read_bytes()
        self.addCleanup(draft.write_bytes, original)
        text = "Update the draft."
        message_id = bridge.store.submit(key, text)
        gui_thread = get_ident()
        begin_entered, finish_entered = Event(), Event()
        release_begin, release_finish = Event(), Event()
        threads = {}

        def gated(method, entered, release):
            def call(*args, **kwargs):
                threads[entered] = get_ident()
                entered.set()
                # Let a GUI-thread regression fail the assertion without stalling Qt.
                if get_ident() != gui_thread and not release.wait(10):
                    raise ValueError(f"Test did not release {method.__name__}")
                return method(*args, **kwargs)
            return call

        def stream(*args, **kwargs):
            draft.write_bytes(b"updated draft\n")
            yield "messages", (AIMessageChunk(content="Updated."), {"langgraph_node": "model"})

        agent = SimpleNamespace(stream=stream)
        with (
            patch("fireflyccw.conversation.window.open_agent", return_value=nullcontext((agent, {}))),
            patch.object(store, "begin_run", side_effect=gated(store.begin_run, begin_entered, release_begin)) as begin,
            patch.object(store, "finish_run", side_effect=gated(store.finish_run, finish_entered, release_finish)) as finish,
        ):
            try:
                bridge.start_request(key, message_id, text, object())
                self.wait_for(begin_entered.is_set, "the review baseline")
                self.assertNotEqual(threads[begin_entered], gui_thread)
                self.assertEqual(bridge.busy_id, key)
                self.assertEqual(draft.read_bytes(), original)
                release_begin.set()

                self.wait_for(finish_entered.is_set, "review finalization", timeout_ms=45000)
                self.assertNotEqual(threads[finish_entered], gui_thread)
                self.assertEqual(bridge.busy_id, key)
                self.assertEqual(draft.read_text(encoding="utf-8"), "updated draft\n")
                self.assertTrue(store.snapshot_truncated)
            finally:
                release_begin.set()
                release_finish.set()
                self.wait_for(lambda: bridge.worker is None, "the request worker to exit", timeout_ms=45000)
            begin.assert_called_once()
            finish.assert_called_once()

        user, assistant = bridge.store.messages(key)
        self.assertEqual(user["status"], "sent")
        self.assertEqual((assistant["role"], assistant["content"]), ("assistant", "Updated."))
        summary = assistant["review"]
        self.assertIsNotNone(summary)
        self.assertEqual(summary["change_count"], 1)
        self.assertEqual(summary["files"], [{
            "path": "root.md", "kind": "modified", "added_lines": 1, "deleted_lines": 1,
            "status": "pending",
        }])
        run = store.run_payload(summary["run_id"])
        self.assertEqual(run["status"], "finished")
        change, = run["changes"]
        self.assertEqual((change["path"], change["kind"]), ("root.md", "modified"))
        hunk, = change["hunks"]
        self.assertEqual((hunk["before"], hunk["after"]), ("root", "updated draft"))

        pending = []
        bridge.changed.connect(lambda raw: pending.append(json.loads(raw)["pending_review"]))
        with patch.object(store, "run_payload", wraps=store.run_payload) as run_payload:
            bridge.publish()
            bridge.publish()
            self.assertEqual(pending, [1, 1])
            self.assertEqual(json.loads(review.readFilePreview("root.md"))["content"], "updated draft\n")
            run_payload.assert_not_called()
