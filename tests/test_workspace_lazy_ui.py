"""Lazy workspace tree contracts exercised in the real ConversationWindow page."""

import json
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.window import ConversationWindow
from fireflyccw.smoke import OfflineModel


class WorkspaceLazySourceTests(unittest.TestCase):
    def test_workspace_does_not_use_inner_html(self):
        source = Path(__file__).resolve().parents[1] / "src/fireflyccw/conversation/web/workspace.js"
        self.assertNotIn("innerHTML", source.read_text(encoding="utf-8"))


class WorkspaceLazyWebEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def _wait_ms(self, ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def _until(self, predicate, timeout_ms=8000):
        for _ in range(0, timeout_ms, 40):
            if predicate():
                return
            self._wait_ms(40)
        self.fail("Condition timed out")

    def _js(self, code):
        box = {}
        loop = QEventLoop()

        def callback(value):
            box["value"] = value
            loop.quit()

        self.win.view.page().runJavaScript(code, callback)
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(8000)
        loop.exec()
        timer.stop()
        self.assertIn("value", box, "WebEngine JavaScript callback timed out")
        return box["value"]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.win = ConversationWindow(
            root=root / "data",
            model_factory=lambda _: OfflineModel(),
            settings_path=root / ".env",
            settings_environ={},
        )
        self.addCleanup(self._close_window)
        self.win.review.timer.stop()
        self.win.show()
        self._until(lambda: self._js("Boolean(window.fireflyUIState && window.workspaceUI)"))
        self._js("""
            window.workspaceUI.context({mode: "chat", active_project: null});
            // Remove the real bridge's button listeners before binding the mock.
            for (const id of ["workspace-explorer", "explorer-toggle"]) {
                const node = document.getElementById(id);
                node.replaceWith(node.cloneNode(true));
            }
            window.lazyTest = {
                calls: [],
                requestTimes: [],
                legacyCalls: 0,
                listeners: [],
                pending: [],
                defer: false,
                truncated: {},
                changeMap: {},
                created: [],
                row: path => [...document.querySelectorAll("#explorer-tree .explorer-item")]
                    .find(node => node.dataset.path === path)
            };
            (() => {
                const test = window.lazyTest;
                const entry = test.entry = (path, kind) => ({
                    path, kind, name: path.split("/").pop(),
                    parent: path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "",
                    depth: path.split("/").length - 1, supported: kind === "file",
                    suffix: kind === "file" ? ".md" : "", size: 0
                });
                const directories = test.directories = {
                    "": [entry("notes", "dir"), entry("drafts", "dir"),
                         entry("outline.md", "file")],
                    notes: [entry("notes/deep", "dir"), entry("notes/readme.md", "file")],
                    drafts: [entry("drafts/draft.md", "file")],
                    "notes/deep": [entry("notes/deep/nested.md", "file")]
                };
                const response = (parent, entries) => JSON.stringify({
                    ok: true, project: test.project, parent,
                    root_path: test.path, root_name: test.path.split("/").pop(),
                    is_custom: true, entries,
                    truncated: Boolean(test.truncated[parent]), change_map: test.changeMap
                });
                test.review = {
                    changed: {
                        connect: callback => test.listeners.push(callback),
                        emit: () => test.listeners.forEach(callback => callback())
                    },
                    listDirectory: (path, callback) => {
                        test.calls.push(path);
                        test.requestTimes.push(performance.now());
                        const raw = response(path, directories[path] || []);
                        if (test.defer) test.pending.push(() => callback(raw));
                        else setTimeout(() => callback(raw), 0);
                    },
                    // Record legacy calls so falling back cannot silently pass these tests.
                    workspaceTree: callback => {
                        test.legacyCalls++;
                        const raw = response("", Object.values(directories).flat());
                        setTimeout(() => callback(raw), 0);
                    },
                    createFile: (path, callback) => {
                        test.created.push(path);
                        const file = entry(path, "file");
                        directories[file.parent].push(file);
                        test.review.changed.emit();
                        setTimeout(() => callback(JSON.stringify({ok: true, path})), 0);
                    }
                };
                test.context = (project, path) => {
                    test.project = project;
                    test.path = path;
                    window.workspaceUI.context({
                        mode: "writing", active_project: project,
                        workspace: {path, name: path.split("/").pop(), custom: false}
                    });
                };
                window.workspaceUI.bind({}, test.review);
                test.context("lazy-project", "D:/lazy-project");
            })();
        """)
        self.assertEqual(self._js("window.lazyTest.listeners.length"), 1)

    def _close_window(self):
        self.win.review.timer.stop()
        self.win.shutdown()
        self.win.close()
        self.win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def _calls(self):
        return json.loads(self._js("JSON.stringify(window.lazyTest.calls)"))

    def _open(self):
        self._js("window.workspaceUI.setOpen(true, false)")
        self._until(lambda: self._js("Boolean(window.lazyTest.row('outline.md'))"))
        self._wait_ms(350)  # Also catch deferred prefetches beyond the 250 ms debounce.

    def _expand_notes(self):
        self._js("window.lazyTest.row('notes').click()")
        self._until(lambda: self._js("Boolean(window.lazyTest.row('notes/readme.md'))"))
        self._wait_ms(350)

    def test_first_open_requests_only_root(self):
        self._open()
        self.assertEqual(self._calls(), [""])
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), 0)
        self.assertFalse(self._js("document.getElementById('workspace-explorer').hidden"))
        self.assertTrue(self._js("Boolean(window.lazyTest.row('notes') && window.lazyTest.row('drafts'))"))
        self.assertFalse(self._js("Boolean(window.lazyTest.row('notes/readme.md'))"))
        self.assertFalse(self._js("Boolean(window.lazyTest.row('drafts/draft.md'))"))

    def test_expand_requests_only_clicked_directory_and_preserves_siblings(self):
        self._js("""
            window.lazyTest.changeMap = {
                "outline.md": {kind: "modified", status: "pending", run_id: "old-run"}
            };
            window.lazyTest.previews = [];
            window.reviewUI.openAt = (run, path) => window.lazyTest.previews.push([run, path]);
        """)
        self._open()
        self._js("""
            window.lazyTest.sibling = window.lazyTest.row("drafts");
            window.lazyTest.rootFile = window.lazyTest.row("outline.md");
            window.lazyTest.rootFile.click();
            window.lazyTest.changeMap = {
                "outline.md": {kind: "modified", status: "pending", run_id: "latest-run"}
            };
            window.lazyTest.defer = true;
            window.lazyTest.row("notes").click();
            for (let i = 0; i < 3; i++) {
                window.lazyTest.row("notes").click();
                window.lazyTest.row("notes").click();
            }
        """)
        self.assertEqual(self._calls(), ["", "notes"])
        self.assertEqual(self._js("window.lazyTest.pending.length"), 1)
        self.assertFalse(self._js("Boolean(window.lazyTest.row('notes/readme.md'))"))
        self.assertTrue(self._js("""
            window.lazyTest.row("notes").getAttribute("aria-expanded") === "true" &&
            document.querySelector("#explorer-tree .explorer-children .explorer-note")
                .textContent.includes("加载中")
        """))
        self._js("""
            window.lazyTest.defer = false;
            window.lazyTest.pending.shift()();
        """)
        self._until(lambda: self._js("Boolean(window.lazyTest.row('notes/readme.md'))"))
        self._wait_ms(350)
        self.assertEqual(self._calls(), ["", "notes"])
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), 0)
        self.assertTrue(self._js("""
            window.lazyTest.sibling === window.lazyTest.row("drafts") &&
            window.lazyTest.rootFile === window.lazyTest.row("outline.md")
        """))
        self.assertTrue(self._js("""
            Boolean(window.lazyTest.row("notes/readme.md").closest(".explorer-children")) &&
            !window.lazyTest.row("notes/readme.md").closest(".explorer-children").hidden
        """))
        self.assertTrue(self._js("Boolean(window.lazyTest.row('notes/deep'))"))
        self.assertFalse(self._js("Boolean(window.lazyTest.row('notes/deep/nested.md'))"))
        self._js("""
            window.lazyTest.rootFile.click();
            window.lazyTest.row("notes/readme.md").click();
        """)
        self.assertEqual(
            json.loads(self._js("JSON.stringify(window.lazyTest.previews)")),
            [["old-run", "outline.md"], ["latest-run", "outline.md"], ["", "notes/readme.md"]],
        )

    def test_collapse_and_reexpand_reuses_cache_and_mounted_children(self):
        self._open()
        self._expand_notes()
        self._js("""
            window.lazyTest.child = window.lazyTest.row("notes/readme.md");
            window.lazyTest.children = window.lazyTest.child.closest(".explorer-children");
            window.lazyTest.row("notes").click();
        """)
        self.assertTrue(self._js("""
            Boolean(window.lazyTest.children) && window.lazyTest.children.hidden &&
            window.lazyTest.child.isConnected
        """))
        self._js("window.lazyTest.row('notes').click()")
        self._wait_ms(350)
        self.assertEqual(self._calls(), ["", "notes"])
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), 0)
        self.assertTrue(self._js("""
            !window.lazyTest.children.hidden &&
            window.lazyTest.child === window.lazyTest.row("notes/readme.md") &&
            window.lazyTest.children === window.lazyTest.child.closest(".explorer-children")
        """))

    def test_changed_storm_while_closed_makes_no_directory_requests(self):
        self._open()
        self._js("window.workspaceUI.setOpen(false, true)")
        self.assertTrue(self._js("document.getElementById('workspace-explorer').hidden"))
        before = self._calls()
        legacy_before = self._js("window.lazyTest.legacyCalls")
        for _ in range(5):
            self._js("window.lazyTest.review.changed.emit()")
            self._wait_ms(40)
        self._wait_ms(500)
        self.assertEqual(self._calls(), before)
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), legacy_before)

    def _changed_burst(self, expected):
        self._js("""
            window.lazyTest.calls = [];
            window.lazyTest.requestTimes = [];
            window.lazyTest.burstDone = false;
            [0, 80, 160, 240, 320].forEach((delay, index) => setTimeout(() => {
                window.lazyTest.lastChange = performance.now();
                window.lazyTest.review.changed.emit();
                if (index === 4) window.lazyTest.burstDone = true;
            }, delay));
        """)
        self._until(lambda: self._js("window.lazyTest.burstDone") and len(self._calls()) >= len(expected))
        self._wait_ms(350)
        self.assertCountEqual(self._calls(), expected)
        elapsed = json.loads(self._js("""
            JSON.stringify(window.lazyTest.requestTimes.map(time => time - window.lazyTest.lastChange))
        """))
        # Browser timers may round slightly; all requests must follow the final event.
        self.assertTrue(all(delay >= 240 for delay in elapsed), elapsed)

    def test_changed_debounces_and_refreshes_only_visibly_expanded_directories(self):
        self._open()
        self._expand_notes()
        self._js("""
            window.lazyTest.row("notes/deep").click();
            window.lazyTest.row("drafts").click();
        """)
        self._until(lambda: self._js("""
            Boolean(window.lazyTest.row("notes/deep/nested.md") && window.lazyTest.row("drafts/draft.md"))
        """))
        self._changed_burst(["", "notes", "notes/deep", "drafts"])
        self._js("window.lazyTest.row('notes').click()")
        self.assertTrue(self._js("""
            window.lazyTest.row("notes/deep").getAttribute("aria-expanded") === "true" &&
            window.lazyTest.row("notes/deep").closest(".explorer-children").hidden
        """))
        self._changed_burst(["", "drafts"])
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), 0)

    def test_project_and_path_switches_discard_old_root_and_directory_callbacks(self):
        self._open()
        for project, path in (
            ("other-project", "D:/other-project"),
            ("other-project", "D:/rebound-project"),
        ):
            with self.subTest(project=project, path=path):
                self._expand_notes()
                self._js("""
                    window.lazyTest.calls = [];
                    window.lazyTest.defer = true;
                    window.lazyTest.directories[""].push(window.lazyTest.entry("stale.md", "file"));
                    window.lazyTest.directories.notes.push(window.lazyTest.entry("notes/stale.md", "file"));
                    window.workspaceUI.refresh();
                    window.lazyTest.directories[""].pop();
                    window.lazyTest.directories.notes.pop();
                """)
                self.assertEqual(self._js("window.lazyTest.pending.length"), 2)
                self._js(f"""
                    window.lazyTest.defer = false;
                    window.lazyTest.context({json.dumps(project)}, {json.dumps(path)});
                """)
                self._until(lambda: self._js("Boolean(window.lazyTest.row('outline.md'))"))
                self.assertFalse(self._js("Boolean(window.lazyTest.row('notes/readme.md'))"))
                self._expand_notes()
                self._js("""
                    window.lazyTest.currentRoot = window.lazyTest.row("outline.md");
                    window.lazyTest.currentChild = window.lazyTest.row("notes/readme.md");
                    window.lazyTest.pending.splice(0).reverse().forEach(reply => reply());
                """)
                self._wait_ms(350)
                self.assertEqual(self._calls(), ["", "notes", "", "notes"])
                self.assertEqual(self._js("window.fireflyWorkspaceTree.project"), project)
                self.assertEqual(self._js("document.getElementById('explorer-path').textContent"), path)
                self.assertTrue(self._js("""
                    window.lazyTest.currentRoot === window.lazyTest.row("outline.md") &&
                    window.lazyTest.currentChild === window.lazyTest.row("notes/readme.md") &&
                    !window.lazyTest.row("stale.md") && !window.lazyTest.row("notes/stale.md")
                """))
                self._js("""
                    window.lazyTest.row("notes").click();
                    window.lazyTest.row("notes").click();
                """)
                self._wait_ms(350)
                self.assertEqual(self._calls(), ["", "notes", "", "notes"])
                # Leave notes collapsed so the next subtest starts with an expansion.
                self._js("window.lazyTest.row('notes').click()")

    def test_create_refreshes_and_expands_only_parent_with_local_truncation_note(self):
        self._js("window.lazyTest.truncated.notes = true")
        self._open()
        self._expand_notes()
        self._js("""
            window.lazyTest.row("notes").click();
            window.lazyTest.sibling = window.lazyTest.row("drafts");
            window.lazyTest.calls = [];
            document.getElementById("explorer-new-file").click();
            document.getElementById("explorer-create-input").value = "notes/new.md";
            document.getElementById("explorer-create-confirm").click();
        """)
        self._until(lambda: self._js("Boolean(window.lazyTest.row('notes/new.md'))"))
        self._wait_ms(500)  # The create-triggered changed signal must not cause a full refresh.
        self.assertEqual(json.loads(self._js("JSON.stringify(window.lazyTest.created)")), ["notes/new.md"])
        self.assertEqual(self._calls(), ["notes"])
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), 0)
        self.assertTrue(self._js("""
            (() => {
                const children = window.lazyTest.row("notes/new.md").closest(".explorer-children");
                const note = children.lastElementChild;
                return !children.hidden &&
                    window.lazyTest.row("notes").getAttribute("aria-expanded") === "true" &&
                    note.classList.contains("explorer-note") && note.textContent.includes("前 3 项") &&
                    document.querySelectorAll("#explorer-tree .explorer-note").length === 1 &&
                    !document.querySelector("#explorer-tree > .explorer-note") &&
                    window.lazyTest.sibling === window.lazyTest.row("drafts") &&
                    !document.getElementById("explorer-status").textContent.includes("前 3 项");
            })()
        """))

    def test_legacy_workspace_tree_fallback_filters_children_and_reuses_cache(self):
        self._js("delete window.lazyTest.review.listDirectory")
        self._open()
        self.assertEqual(self._calls(), [])
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), 1)
        self.assertFalse(self._js("Boolean(window.lazyTest.row('notes/readme.md'))"))
        self._js("window.lazyTest.sibling = window.lazyTest.row('drafts')")
        self._expand_notes()
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), 2)
        self.assertTrue(self._js("""
            window.lazyTest.sibling === window.lazyTest.row("drafts") &&
            Boolean(window.lazyTest.row("notes/deep")) &&
            !window.lazyTest.row("notes/deep/nested.md") && !window.lazyTest.row("drafts/draft.md")
        """))
        self._js("""
            window.lazyTest.row("notes").click();
            window.lazyTest.row("notes").click();
        """)
        self._wait_ms(350)
        self.assertEqual(self._js("window.lazyTest.legacyCalls"), 2)
        self.assertEqual(self._calls(), [])
        self.assertTrue(self._js("""
            !window.lazyTest.row("notes/readme.md").closest(".explorer-children").hidden
        """))


if __name__ == "__main__":
    unittest.main()
