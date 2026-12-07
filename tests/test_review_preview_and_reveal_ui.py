"""Focused WebEngine coverage for the review preview and reveal menu wiring."""

import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer, Qt
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.window import ConversationWindow
from fireflyccw.smoke import OfflineModel


ROOT = Path(__file__).resolve().parents[1]


class ReviewPreviewRevealUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-review-ui-", ignore_cleanup_errors=True)
        self.window = ConversationWindow(
            root=Path(self.temporary.name) / "data",
            model_factory=lambda mode: OfflineModel(),
            settings_path=Path(self.temporary.name) / ".env",
            settings_environ={},
        )
        self.window.show()
        self.until(lambda: self.js("Boolean(window.fireflyUIState)"))

    def tearDown(self):
        self.window.shutdown()
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents()
        self.app.processEvents()
        self.temporary.cleanup()

    def js(self, code):
        result = []
        loop = QEventLoop()
        self.window.view.page().runJavaScript(code, lambda value: (result.append(value), loop.quit()))
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        self.assertTrue(result, "WebEngine JavaScript callback timed out")
        return result[0]

    def until(self, predicate, seconds=10):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            loop = QEventLoop()
            QTimer.singleShot(25, loop.quit)
            loop.exec()
        self.fail("Timed out waiting for WebEngine state")

    def test_review_preview_expand_jump_and_reveal_payload(self):
        result = json.loads(self.js(r"""JSON.stringify((() => { try {
          const state = {...window.fireflyUIState, active: "review-ui-test", messages: [
            {id: 1, role: "assistant", status: "sent", content: "改好了",
             review: {run_id: "run-7", added_lines: 5, deleted_lines: 2, files: [
               {path: "报告/结果.html", kind: "modified", added_lines: 5, deleted_lines: 2}
             ]}}
          ]};
          render(JSON.stringify(state));
          const card = document.querySelector(".inline-review-card");
          const files = card.querySelector(".inline-review-files");
          const toggle = card.querySelector(".inline-review-toggle");
          const open = card.querySelector(".inline-review-open");
          const collapsedBefore = files.hidden;
          const expandedBefore = toggle.getAttribute("aria-expanded");
          const calls = [];
          window.reviewUI.openAt = (run, path) => calls.push([run, path]);
          toggle.click();
          open.click();
          card.querySelector(".inline-review-file").click();
          window.fireflyRevealFile = payload => { window.__revealPayload = payload; };
          card.querySelector(".inline-review-file").dispatchEvent(
            new MouseEvent("contextmenu", {bubbles: true, clientX: 10, clientY: 10}));
          document.querySelector(".firefly-context-menu-item")?.click();
          // Re-render and verify expanded visual classes persist.
          render(JSON.stringify({...state, messages: [
            {...state.messages[0], content: "改好了（已刷新）"}
          ]}));
          const cardAfter = document.querySelector(".inline-review-card");
          return {
            summary: toggle.textContent,
            collapsedBefore,
            expandedBefore,
            collapsed: files.hidden,
            expanded: toggle.getAttribute("aria-expanded"),
            persistedExpandedClass: cardAfter.classList.contains("is-expanded")
              && cardAfter.querySelector(".inline-review-toggle").classList.contains("is-expanded")
              && !cardAfter.querySelector(".inline-review-files").hidden,
            calls,
            payload: window.__revealPayload || null,
            menu: !document.querySelector(".firefly-context-menu")?.hidden
          };
        } catch (error) { return {error: String(error)}; } })())"""))
        self.assertIsInstance(result, dict, result)
        self.assertNotIn("error", result, result)
        self.assertIn("1 个文件已改动", result["summary"])
        self.assertIn("+5", result["summary"])
        self.assertIn("-2", result["summary"])
        self.assertTrue(result["collapsedBefore"])
        self.assertEqual(result["expandedBefore"], "false")
        self.assertFalse(result["collapsed"])
        self.assertEqual(result["expanded"], "true")
        self.assertTrue(result["persistedExpandedClass"])
        self.assertEqual(result["calls"], [["run-7", "报告/结果.html"], ["run-7", "报告/结果.html"]])
        self.assertEqual(result["payload"]["kind"], "workspace")
        self.assertEqual(result["payload"]["path"], "报告/结果.html")
        self.assertFalse(result["menu"])

    def test_context_menu_for_figure_attachment_and_async_inline_code(self):
        setup = json.loads(self.js(r"""JSON.stringify((() => { try {
          const revealed = [];
          const checks = [];
          window.fireflyRevealFile = payload => { revealed.push(payload); };
          window.__revealedPayloads = revealed;
          window.__canRevealChecks = checks;
          bridge = {
            ...(bridge || {}),
            canRevealFile: (raw, cb) => {
              checks.push(JSON.parse(raw));
              window.setTimeout(() => cb(JSON.stringify({ok: true, exists: true})), 20);
            },
          };
          const state = {
            ...window.fireflyUIState,
            active: "conv-reveal-1",
            messages: [
              {
                id: 10, role: "user", status: "sent", content: "看附件",
                attachments: [{id: "att-42", name: "data.csv", kind: "text", size: 128}],
              },
              {
                id: 11, role: "assistant", status: "sent",
                content: "结果已导出到 `输出/汇报.html`。\n\n![图表](firefly-figure://0123456789abcdef0123456789abcdef.png)",
              },
            ],
          };
          render(JSON.stringify(state));
          const att = document.querySelector(".attachment-card");
          att.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, clientX: 20, clientY: 20}));
          document.querySelector(".firefly-context-menu-item")?.click();
          const fig = document.querySelector(".md-figure-img");
          fig.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, clientX: 30, clientY: 30}));
          document.querySelector(".firefly-context-menu-item")?.click();
          const code = document.querySelector(".message.assistant .md-inline-code");
          code.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, clientX: 40, clientY: 40}));
          return {
            attId: att?.dataset.attachmentId || "",
            figId: fig?.dataset.figureId || "",
            codeText: code?.textContent || "",
            codeIsPath: code?.classList.contains("md-inline-code-path") || false,
          };
        } catch (error) { return {error: String(error)}; } })())"""))
        self.assertNotIn("error", setup, setup)
        self.assertEqual(setup["attId"], "att-42")
        self.assertEqual(setup["figId"], "0123456789abcdef0123456789abcdef.png")
        self.assertEqual(setup["codeText"], "输出/汇报.html")
        self.assertTrue(setup["codeIsPath"])
        self.until(lambda: self.js("Boolean(!document.querySelector('.firefly-context-menu')?.hidden)"))
        after = json.loads(self.js(r"""JSON.stringify((() => {
          const label = document.querySelector(".firefly-context-menu-item")?.textContent || "";
          document.querySelector(".firefly-context-menu-item")?.click();
          return {
            label,
            checks: window.__canRevealChecks || [],
            revealed: window.__revealedPayloads || [],
          };
        })())"""))
        self.assertIn("在文件管理器中打开", after["label"])
        self.assertEqual(after["checks"], [{"kind": "auto", "path": "输出/汇报.html", "conversation_id": "conv-reveal-1"}])
        self.assertEqual(after["revealed"], [
            {"kind": "attachment", "attachment_id": "att-42", "conversation_id": "conv-reveal-1"},
            {"kind": "figure", "figure_id": "0123456789abcdef0123456789abcdef.png", "conversation_id": "conv-reveal-1"},
            {"kind": "auto", "path": "输出/汇报.html", "conversation_id": "conv-reveal-1"},
        ])

    def test_review_open_at_switches_historical_run_without_dropping_path(self):
        setup = json.loads(self.js(r"""JSON.stringify((() => { try {
          const makeRun = (id, path) => ({
            id, status: "done", started_at: "2026-12-06T08:00:00",
            changes: [{
              path, kind: "modified", status: "pending",
              added_lines: 2, deleted_lines: 1,
              hunks: [{id: "h1", status: "pending", old_start: 1, old_count: 1, new_start: 1, new_count: 2,
                       lines: [{kind: "del", text: "old"}, {kind: "add", text: "new"}]}],
            }],
          });
          let activeRun = makeRun("run-new", "src/new.py");
          const openFileCalls = [];
          const listeners = [];
          window.__openFileCalls = openFileCalls;
          const fakeChannel = {
            changed: {connect: fn => listeners.push(fn)},
            snapshot: cb => window.setTimeout(() => cb(JSON.stringify({
              project: "proj-1", busy: false, runs: [activeRun], run: activeRun, files: [],
            })), 10),
            openFile: (runId, path, cb) => {
              openFileCalls.push([runId, path]);
              window.setTimeout(() => {
                activeRun = makeRun(runId, path);
                const raw = JSON.stringify({project: "proj-1", busy: false, runs: [activeRun], run: activeRun, files: []});
                listeners.forEach(fn => fn());
                cb?.(raw);
              }, 15);
            },
            selectRun: () => {},
          };
          window.reviewUI.bind(fakeChannel);
          window.reviewUI.context({mode: "code", active_project: "proj-1", busy: false});
          window.reviewUI.openAt("run-old", "src/target.py");
          return {ok: true};
        } catch (error) { return {error: String(error)}; } })())"""))
        self.assertNotIn("error", setup, setup)
        self.until(lambda: self.js("window.fireflyReviewState?.run?.id === 'run-old'"))
        self.until(lambda: self.js("Boolean(document.querySelector('.review-file-card[data-path=\"src/target.py\"]'))"))
        result = json.loads(self.js(r"""JSON.stringify({
          calls: window.__openFileCalls || [],
          runId: window.fireflyReviewState?.run?.id || "",
          title: document.getElementById("review-title")?.textContent || "",
          hasCard: Boolean(document.querySelector('.review-file-card[data-path="src/target.py"]')),
        })"""))
        self.assertEqual(result["calls"], [["run-old", "src/target.py"]])
        self.assertEqual(result["runId"], "run-old")
        self.assertEqual(result["title"], "src/target.py")
        self.assertTrue(result["hasCard"])

    def test_reveal_targets_are_wired_for_all_frontend_surfaces(self):
        app = (ROOT / "src/fireflyccw/conversation/web/app.js").read_text(encoding="utf-8")
        review = (ROOT / "src/fireflyccw/conversation/web/review.js").read_text(encoding="utf-8")
        workspace = (ROOT / "src/fireflyccw/conversation/web/workspace.js").read_text(encoding="utf-8")
        markdown = (ROOT / "src/fireflyccw/conversation/web/markdown.js").read_text(encoding="utf-8")
        self.assertIn('kind: "figure"', app)
        self.assertIn('kind: "attachment"', app)
        self.assertIn('kind: "auto"', app)
        self.assertIn("bridge.canRevealFile", app)
        self.assertIn("window.fireflyContextMenu", review)
        self.assertIn("window.fireflyContextMenu", workspace)
        self.assertIn("pendingTarget.attempted", review)
        self.assertIn("api.openFile", review)
        self.assertIn("is-jump-highlight", review)
        self.assertIn("xlsx|pptx|csv", markdown)

    def test_end_to_end_live_webchannel_review_jump_and_reveal(self):
        workspace = Path(self.temporary.name) / "repo"
        (workspace / "src").mkdir(parents=True)
        target_a = workspace / "src" / "alpha.py"
        target_b = workspace / "src" / "beta.py"
        target_a.write_text("a = 1\n", encoding="utf-8")
        target_b.write_text("b = 1\n", encoding="utf-8")

        bridge = self.window.bridge
        project = bridge.store.create_project(name="demo", mode="code", workspace_path=workspace)
        project_id = project["id"]
        bridge.active_projects["code"] = project_id
        bridge.switchMode("code")
        bridge.newConversation()
        conv_id = bridge.active["code"]

        review_store = self.window.review.store(project_id)
        run1 = review_store.begin_run("first")
        target_a.write_text("a = 2\nprint(a)\n", encoding="utf-8")
        payload1 = review_store.finish_run(run1)
        run2 = review_store.begin_run("second")
        target_b.write_text("b = 2\n", encoding="utf-8")
        payload2 = review_store.finish_run(run2)

        from fireflyccw.review.bridge import summarize_review
        bridge.store.append(conv_id, "user", "改一下 alpha")
        bridge.store.append(
            conv_id,
            "assistant",
            "已更新 `src/alpha.py`。",
            review=summarize_review(payload1),
        )
        bridge.store.append(conv_id, "user", "改一下 beta")
        bridge.store.append(
            conv_id,
            "assistant",
            "已更新 `src/beta.py`。",
            review=summarize_review(payload2),
        )
        bridge.publish()

        self.until(lambda: self.js("document.querySelectorAll('.inline-review-card').length === 2"))

        # Click "审视" on the OLDER turn (run1) and verify real ReviewBridge.openFile switches run & focuses src/alpha.py
        self.js("document.querySelectorAll('.inline-review-card')[0].querySelector('.inline-review-open').click()")
        self.until(lambda: self.js(f"window.fireflyReviewState?.run?.id === {json.dumps(run1)}"))
        self.until(lambda: self.js("Boolean(document.querySelector('.review-file-card[data-path=\"src/alpha.py\"]'))"))

        # Right-click inline code `src/alpha.py` in assistant message -> real bridge.canRevealFile + revealInFileManager
        revealed = []
        with patch("fireflyccw.conversation.window._reveal_local_path", side_effect=lambda p: (revealed.append(p), True)[1]):
            self.js(r"""(() => {
              const code = [...document.querySelectorAll(".message.assistant .md-inline-code")]
                .find(node => node.textContent.trim() === "src/alpha.py");
              code.dispatchEvent(new MouseEvent("contextmenu", {bubbles: true, cancelable: true, clientX: 120, clientY: 120}));
            })()""")
            self.until(lambda: self.js("Boolean(!document.querySelector('.firefly-context-menu')?.hidden)"))
            self.js("document.querySelector('.firefly-context-menu-item')?.click()")
            self.until(lambda: len(revealed) == 1)

        self.assertEqual(revealed[0].resolve(), target_a.resolve())


if __name__ == "__main__":
    unittest.main()
