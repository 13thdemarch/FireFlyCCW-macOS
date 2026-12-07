"""Clipboard attachment tests for the store, bridge, and real WebEngine UI."""

import base64
import json
import sys
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QMimeData, QTimer, QUrl, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation.store import MAX_ATTACHMENT_SIZE, ConversationStore
from fireflyccw.conversation.thumbnails import attachment_preview
from fireflyccw.conversation.window import ConversationBridge, ConversationWindow
from fireflyccw.smoke import OfflineModel


class StorePasteTests(unittest.TestCase):
    def test_add_attachment_bytes_writes_supported_files_and_metadata(self):
        with TemporaryDirectory() as directory:
            store = ConversationStore(Path(directory))
            key = store.create("chat")
            cases = [
                ("paper.pdf", b"%PDF-1.7\n", "application/pdf"),
                ("notes.txt", b"hello", "text/plain"),
                ("screenshot", b"\x89PNG\r\n\x1a\n", "image/png"),
            ]
            for name, data, mime in cases:
                item = store.add_attachment_bytes(key, name, data, mime)
                self.assertEqual(item["size"], len(data))
                self.assertEqual(item["mime"], mime)
                self.assertEqual(Path(item["name"]).suffix, ".png" if mime == "image/png" else Path(name).suffix)
                path = store.attachments_root / key / item["stored_name"]
                self.assertEqual(path.read_bytes(), data)
            self.assertEqual(len(store.attachments(key)), 3)
            store.close()

    def test_add_attachment_bytes_rejects_empty_and_oversize(self):
        with TemporaryDirectory() as directory:
            store = ConversationStore(Path(directory))
            key = store.create("chat")
            with self.assertRaisesRegex(ValueError, "内容为空"):
                store.add_attachment_bytes(key, "empty.txt", b"")
            with self.assertRaisesRegex(ValueError, "50 MB"):
                store.add_attachment_bytes(key, "large.bin", b"x" * (MAX_ATTACHMENT_SIZE + 1))
            store.close()

    def test_add_attachment_rejects_external_attachment_directory_link(self):
        with TemporaryDirectory() as directory, TemporaryDirectory() as outside_dir:
            root = Path(directory)
            outside = Path(outside_dir)
            store = ConversationStore(root)
            key = store.create("chat")
            source = root / "source.txt"
            source.write_text("source", encoding="utf-8")
            alias = store.attachments_root / key
            alias.parent.mkdir(parents=True, exist_ok=True)
            try:
                alias.symlink_to(outside, target_is_directory=True)
            except (NotImplementedError, OSError) as error:
                if sys.platform != "win32":
                    store.close()
                    self.skipTest(f"Directory links unavailable: {error}")
                from _winapi import CreateJunction
                CreateJunction(str(outside), str(alias))
            try:
                with self.assertRaisesRegex(ValueError, "符号链接|目录联接"):
                    store.add_attachment(key, source)
            finally:
                store.close()


class BridgePasteTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-paste-")
        self.root = Path(self.temporary.name)
        self.bridge = ConversationBridge(None, root=self.root)
        self.mime = QMimeData()
        self.bridge.clipboard_provider = lambda: self.mime

    def tearDown(self):
        self.bridge.stop_memory()
        self.bridge.store.close()
        self.temporary.cleanup()

    def test_local_files_and_folder_are_handled_without_crashing(self):
        files = []
        for name, data in (
            ("paper.pdf", b"%PDF-1.7"),
            ("brief.docx", b"PK\x03\x04"),
            ("notes.txt", b"hello"),
        ):
            path = self.root / name
            path.write_bytes(data)
            files.append(QUrl.fromLocalFile(str(path)))
        self.mime.setUrls(files)
        result = json.loads(self.bridge.pasteClipboard())
        self.assertEqual(result, {"handled": True, "kind": "files", "count": 3})
        self.assertEqual(len(self.bridge.store.attachments(self.bridge.active["chat"])), 3)

        folder = self.root / "folder"
        folder.mkdir()
        self.mime.setUrls([QUrl.fromLocalFile(str(folder))])
        result = json.loads(self.bridge.pasteClipboard())
        self.assertTrue(result["handled"])
        self.assertIn("只能上传文件，不能上传文件夹", self.bridge.notice)

    def test_image_and_text_clipboard_priority(self):
        image = QImage(16, 16, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.red)
        self.mime.setImageData(image)
        result = json.loads(self.bridge.pasteClipboard())
        self.assertEqual(result["kind"], "image")
        item = self.bridge.store.attachments(self.bridge.active["chat"])[0]
        self.assertEqual(item["mime"], "image/png")
        self.assertTrue(item["name"].endswith(".png"))
        self.assertTrue(attachment_preview(
            self.bridge.store.attachments_root / self.bridge.active["chat"], item["stored_name"]
        ))

        mixed = QMimeData()
        mixed.setText("copied spreadsheet cell")
        mixed.setImageData(image)
        self.bridge.clipboard_provider = lambda: mixed
        self.assertFalse(json.loads(self.bridge.pasteClipboard())["handled"])
        self.assertEqual(len(self.bridge.store.attachments(self.bridge.active["chat"])), 1)

        plain = QMimeData()
        plain.setText("ordinary text")
        self.bridge.clipboard_provider = lambda: plain
        self.assertFalse(json.loads(self.bridge.pasteClipboard())["handled"])

    def test_base64_paste_valid_invalid_and_oversize(self):
        payload = json.dumps([{
            "name": "pasted.txt",
            "mime": "text/plain",
            "data_base64": base64.b64encode(b"hello").decode(),
        }])
        result = json.loads(self.bridge.addPastedFiles(payload))
        self.assertEqual(result, {"ok": True, "added": 1, "errors": []})

        result = json.loads(self.bridge.addPastedFiles(json.dumps([{
            "name": "bad.bin", "data_base64": "%%%not-base64%%%",
        }])))
        self.assertFalse(result["ok"])
        self.assertIn("base64", result["errors"][0])

        result = json.loads(self.bridge.addPastedFiles(json.dumps([{
            "name": "large.bin",
            "data_base64": base64.b64encode(b"x" * (MAX_ATTACHMENT_SIZE + 1)).decode(),
        }])))
        self.assertFalse(result["ok"])
        self.assertIn("50 MB", result["errors"][0])

    def test_copy_text_writes_clipboard(self):
        captured = []
        self.bridge.clipboard_writer = captured.append
        self.assertTrue(self.bridge.copyText("<svg><circle r='5'/></svg>"))
        self.assertEqual(captured, ["<svg><circle r='5'/></svg>"])


class WebEnginePasteTests(unittest.TestCase):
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
        self.temporary = TemporaryDirectory(prefix="firefly-web-paste-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.window = ConversationWindow(
            root=self.root,
            model_factory=lambda mode: OfflineModel(),
            settings_path=self.root / ".env",
            settings_environ={},
        )
        self.addCleanup(self._cleanup_window)
        self.bridge = self.window.bridge
        self.window.show()
        self.until(lambda: self.js("Boolean(window.fireflyUIState)"))

    def _cleanup_window(self):
        self.window.review.timer.stop()
        self.window.shutdown()
        self.window.hide()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def until(self, predicate, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Timed out waiting for WebEngine state")

    def js(self, code):
        loop, result = QEventLoop(), []
        self.window.view.page().runJavaScript(code, lambda value: (result.append(value), loop.quit()))
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        self.assertTrue(result, "WebEngine JavaScript callback timed out")
        return result[0]

    def dispatch_file_paste(self, name, mime, data):
        script = f"""(() => {{
            const file = new File([{json.dumps(data.decode('latin1'))}], {json.dumps(name)}, {{type: {json.dumps(mime)}}});
            const dt = {{files: [file], items: [], types: ["Files"], getData: () => ""}};
            const event = new Event("paste", {{bubbles: true, cancelable: true}});
            Object.defineProperty(event, "clipboardData", {{value: dt}});
            document.getElementById("input").dispatchEvent(event);
        }})()"""
        self.js(script)

    def test_file_image_text_and_dialog_paste_paths(self):
        file_path = self.root / "pasted.pdf"
        file_path.write_bytes(b"%PDF-1.7")
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(file_path))])
        self.bridge.clipboard_provider = lambda: mime
        self.dispatch_file_paste("pasted.pdf", "application/pdf", b"%PDF-1.7")
        self.until(lambda: self.js("document.querySelectorAll('#attachments .attachment-card').length") == 1)
        self.assertFalse(self.js("document.getElementById('send').disabled"))

        image = QImage(8, 8, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.blue)
        image_mime = QMimeData()
        image_mime.setImageData(image)
        self.bridge.clipboard_provider = lambda: image_mime
        self.dispatch_file_paste("screenshot.png", "image/png", b"png")
        self.until(lambda: self.js("document.querySelectorAll('#attachments .attachment-preview').length") == 1)

        clipboard = QApplication.clipboard()
        old_text = clipboard.text()
        clipboard.setText("普通文字粘贴")
        self.window.view.setFocus()
        self.window.view.page().triggerAction(self.window.view.page().WebAction.Paste)
        self.until(lambda: self.js("document.getElementById('input').value.includes('普通文字粘贴')"))
        self.assertEqual(self.js("document.querySelectorAll('#attachments .attachment-card').length"), 2)

        self.js("document.getElementById('settings-dialog').showModal(); document.getElementById('api-name').focus()")
        self.assertTrue(self.js("""(() => {
            const event = new Event("paste", {bubbles: true, cancelable: true});
            Object.defineProperty(event, "clipboardData", {
                value: {files: [], items: [], types: ["text/plain"], getData: () => "设置输入"}
            });
            return document.getElementById("api-name").dispatchEvent(event);
        })()"""))
        clipboard.setText(old_text)

    def test_code_block_copy_writes_clipboard_via_bridge(self):
        svg_code = '<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'
        key = self.bridge.store.create("chat")
        self.bridge.active["chat"] = key
        self.bridge.store.append(key, "assistant", f"```svg\n{svg_code}\n```")
        self.bridge.publish()
        self.until(lambda: self.js("Boolean(document.querySelector('.md-code-copy'))"))

        captured = []
        self.bridge.clipboard_writer = captured.append
        self.js("document.querySelector('.md-code-copy').click()")
        self.until(lambda: captured == [svg_code])
        self.until(lambda: self.js("document.querySelector('.md-code-copy').textContent") == "已复制")


if __name__ == "__main__":
    unittest.main()
