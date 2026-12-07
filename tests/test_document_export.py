import base64
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile
from xml.etree import ElementTree

from fireflyccw.writing import templates as templates_module
from fireflyccw.writing.compliance import audit_academic_compliance
from fireflyccw.writing.exporter import _html, collect_sources, export_document, export_tools
from fireflyccw.writing.templates import apply_academic_template


PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class DocumentExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="firefly-export-test-")
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_builtin_docx_renders_frontmatter_markdown_table_list_quote_and_images(self):
        (self.root / "image.png").write_bytes(PNG)
        figures = self.root / "figures"
        figures.mkdir()
        figure_name = "0123456789abcdef0123456789abcdef.png"
        (figures / figure_name).write_bytes(PNG)
        (self.root / "chapter.md").write_text(
            "---\ntitle: 测试标题\nauthor: 作者\n---\n"
            "# 一级标题\n\n正文 **粗体** *斜体* ~~删除~~ `代码`\n\n"
            "- 列表一\n- 列表二\n\n> 引用\n\n"
            "| A | B |\n| --- | --- |\n| 1 | 2 |\n\n"
            "![本地](image.png)\n\n![生成图](firefly-figure://" + figure_name + ")\n",
            encoding="utf-8",
        )
        result = export_document(self.root, "/chapter.md", output_format="docx", figures_dir=figures)
        self.assertTrue(result["ok"])
        self.assertEqual(result["engine_used"], "builtin")
        with ZipFile(result["host_path"]) as archive:
            self.assertIsNone(archive.testzip())
            xml = archive.read("word/document.xml").decode("utf-8")
            media = [name for name in archive.namelist() if name.startswith("word/media/")]
        self.assertIn("一级标题", xml)
        self.assertIn("粗体", xml)
        self.assertIn("代码", xml)
        self.assertGreaterEqual(len(media), 1)

    def test_folder_natural_and_chinese_order_excludes_skills_and_exports(self):
        for name in ("chapter_10.md", "chapter_2.md", "第一章.md", "第十章.md"):
            (self.root / name).write_text(f"# {name}", encoding="utf-8")
        (self.root / "skills").mkdir()
        (self.root / "skills" / "第三章.md").write_text("# excluded", encoding="utf-8")
        (self.root / "exports").mkdir()
        (self.root / "exports" / "第四章.md").write_text("# excluded", encoding="utf-8")
        sources = collect_sources(self.root, "/")
        self.assertEqual([p.name for p in sources],
                         ["第一章.md", "第十章.md", "chapter_2.md", "chapter_10.md"])
        result = export_document(self.root, "/", output_format="docx", title="整本", author="作者", preset="novel")
        self.assertEqual(result["source_count"], 4)
        with ZipFile(result["host_path"]) as archive:
            xml = archive.read("word/document.xml").decode("utf-8")
        self.assertIn("整本", xml)
        self.assertGreaterEqual(xml.count("w:br"), 3)

    def test_auto_formula_prefers_pandoc_and_failure_falls_back(self):
        (self.root / "formula.md").write_text("# 公式\n\n$E=mc^2$", encoding="utf-8")
        with patch("fireflyccw.writing.exporter.shutil.which", return_value="pandoc"), \
             patch("fireflyccw.writing.exporter.subprocess.run") as run:
            run.return_value.returncode = 0
            with patch("fireflyccw.writing.exporter.os.replace", side_effect=lambda src, dst: Path(dst).write_bytes(b"PK")):
                result = export_document(self.root, "/formula.md", output_format="docx")
        self.assertEqual(result["engine_used"], "pandoc")
        run.assert_called_once()

        with patch("fireflyccw.writing.exporter.shutil.which", return_value="pandoc"), \
             patch("fireflyccw.writing.exporter.subprocess.run", side_effect=TimeoutError("timeout")):
            result = export_document(self.root, "/formula.md", output_format="docx")
        self.assertEqual(result["engine_used"], "builtin")
        self.assertIn("回退", result["fallback_reason"])

    def test_agent_tool_rejects_escape_and_exports(self):
        (self.root / "a.md").write_text("# A", encoding="utf-8")
        tool = export_tools(self.root)[0]
        self.assertFalse(tool.invoke({"source_path": "../a.md"})["ok"])
        result = tool.invoke({"source_path": "/a.md", "output_format": "docx"})
        self.assertTrue(result["ok"])

    def test_pdf_rejects_pandoc_and_exports_report_requested_engine(self):
        (self.root / "a.md").write_text("# A\n\n正文", encoding="utf-8")
        with self.assertRaises(ValueError):
            export_document(self.root, "/a.md", output_format="pdf", engine="pandoc")
        with patch("fireflyccw.writing.exporter._render_pdf", return_value=b"%PDF-test"):
            result = export_document(self.root, "/a.md", output_format="pdf", engine="builtin")
        self.assertEqual(result["requested_engine"], "builtin")

    def test_reparse_points_are_rejected_for_sources_and_automatic_exports(self):
        linked = self.root / "linked"
        linked.mkdir()
        (linked / "chapter.md").write_text("# linked", encoding="utf-8")
        with patch("fireflyccw.writing.exporter._is_link_or_reparse",
                   side_effect=lambda path: Path(path).name == "linked"):
            with self.assertRaises(ValueError):
                collect_sources(self.root, "/linked")

        exports = self.root / "exports"
        exports.mkdir()
        (self.root / "chapter.md").write_text("# chapter", encoding="utf-8")
        with patch("fireflyccw.writing.exporter._is_link_or_reparse",
                   side_effect=lambda path: Path(path).name == "exports"):
            with self.assertRaises(ValueError):
                export_document(self.root, "/chapter.md", output_format="docx")

    def test_compliance_limits_files_and_normalizes_supported_citation_styles(self):
        large = self.root / "large.md"
        with large.open("wb") as stream:
            stream.truncate(5 * 1024 * 1024 + 1)
        with self.assertRaises(ValueError):
            audit_academic_compliance(self.root, "/large.md")

        small = self.root / "small.md"
        small.write_text("# Heading\n\n正文", encoding="utf-8")
        with self.assertRaises(ValueError):
            audit_academic_compliance(self.root, "/small.md", citation_style="apa")
        for style in ("auto", "GB/T 7714-2015"):
            with self.subTest(style=style):
                result = audit_academic_compliance(self.root, "/small.md", citation_style=style)
                self.assertEqual(result["citation_style"], style.lower())

    def test_academic_template_validates_and_quotes_metadata_without_corruption(self):
        for value in ("line\nbreak", "tab\tvalue", "\x01control"):
            with self.subTest(value=repr(value)), self.assertRaises(ValueError):
                apply_academic_template(self.root, "basic", title=value)
        with self.assertRaises(ValueError):
            apply_academic_template(self.root, "basic", author="line\rbreak")

        title = 'A"\\1\\\\:---'
        author = 'B"\\1\\\\:---'
        apply_academic_template(self.root, "cn_thesis", title=title, author=author)
        frontmatter = (self.root / "writing/brief.md").read_text(encoding="utf-8").splitlines()[:4]
        self.assertIn(f"title: {json.dumps(title, ensure_ascii=False)}", frontmatter)
        self.assertIn(f"author: {json.dumps(author, ensure_ascii=False)}", frontmatter)

    def test_academic_template_rolls_back_new_files_but_keeps_existing_files(self):
        existing = self.root / "outline.md"
        existing.write_text("keep me", encoding="utf-8")
        original_replace = templates_module.os.replace
        calls = 0

        def replace_once_then_fail(source, target):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected write failure")
            return original_replace(source, target)

        with patch.object(templates_module.os, "replace", side_effect=replace_once_then_fail), \
                self.assertRaises(OSError):
            apply_academic_template(self.root, "cn_thesis")
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep me")
        self.assertFalse((self.root / "writing/brief.md").exists())
        self.assertFalse((self.root / "drafts").exists())

    def test_pdf_export_works_from_main_and_background_threads(self):
        os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QCoreApplication, QEvent, Qt
        from PySide6.QtWidgets import QApplication
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        app = QApplication.instance() or QApplication([])
        (self.root / "a.md").write_text("# PDF\n\n正文", encoding="utf-8")
        result = export_document(self.root, "/a.md", output_format="pdf")
        self.assertEqual(Path(result["host_path"]).read_bytes()[:5], b"%PDF-")
        values = []
        worker = threading.Thread(
            target=lambda: values.append(export_document(self.root, "/a.md", output_format="pdf"))
        )
        worker.start()
        while worker.is_alive():
            app.processEvents()
            time.sleep(0.01)
        worker.join()
        self.assertEqual(Path(values[0]["host_path"]).read_bytes()[:5], b"%PDF-")
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

    def test_frontend_export_entrypoints_exist(self):
        web = Path(__file__).parents[1] / "src" / "fireflyccw" / "conversation" / "web"
        html = (web / "index.html").read_text(encoding="utf-8")
        workspace = (web / "workspace.js").read_text(encoding="utf-8")
        self.assertIn('id="export-dialog"', html)
        self.assertIn("startExport", workspace)
        self.assertIn("previewExportTargets", workspace)

    def test_pdf_html_embeds_relative_and_generated_images(self):
        (self.root / "drafts").mkdir()
        (self.root / "images").mkdir()
        (self.root / "images" / "pic.png").write_bytes(PNG)
        figures = self.root / "figures"
        figures.mkdir()
        figure_name = "0123456789abcdef0123456789abcdef.png"
        (figures / figure_name).write_bytes(PNG)
        html_text = _html(
            [(self.root / "drafts" / "ch01.md",
              f"![本地](../images/pic.png)\n\n![生成](firefly-figure://{figure_name})", {})],
            root=self.root, figures_dir=figures, preset="academic",
            title=None, author=None, page_break=False,
        )
        self.assertEqual(html_text.count("data:image/png;base64,"), 2)
        self.assertNotIn("firefly-figure://", html_text)
        self.assertNotIn('src="../images/pic.png"', html_text)

    def test_docx_openxml_contains_fonts_quote_and_academic_table_rules(self):
        (self.root / "chapter.md").write_text(
            "# 标题\n\n普通正文\n\n> 引用正文\n\n- 列表项\n\n"
            "| A | B |\n| --- | --- |\n| 1 | 2 |\n", encoding="utf-8",
        )
        result = export_document(self.root, "/chapter.md", output_format="docx", preset="academic")
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        with ZipFile(result["host_path"]) as archive:
            document = ElementTree.fromstring(archive.read("word/document.xml"))
            styles = archive.read("word/styles.xml").decode("utf-8")
        self.assertIn('w:eastAsia="SimSun"', styles)
        paragraphs = document.findall(".//w:body/w:p", ns)
        quote = next(p for p in paragraphs if "".join(p.itertext()).find("引用正文") >= 0)
        quote_ppr = quote.find("w:pPr", ns)
        self.assertIsNotNone(quote_ppr.find("w:ind", ns))
        self.assertIsNotNone(quote_ppr.find("w:shd", ns))
        self.assertIsNotNone(quote_ppr.find("w:pBdr/w:left", ns))
        self.assertTrue(all("".join(p.itertext()).strip() for p in paragraphs
                            if p.find("w:pPr/w:shd", ns) is not None))
        list_item = next(p for p in paragraphs if "列表项" in "".join(p.itertext()))
        self.assertIsNone(list_item.find("w:pPr/w:ind[@w:firstLine]", ns))
        table = document.find(".//w:tbl", ns)
        borders = table.find("w:tblPr/w:tblBorders", ns)
        self.assertEqual(borders.find("w:top", ns).get("{%s}val" % ns["w"]), "single")
        self.assertEqual(borders.find("w:insideV", ns).get("{%s}val" % ns["w"]), "nil")

    def test_pandoc_temp_output_is_created_next_to_final_output(self):
        (self.root / "formula.md").write_text("# 公式\n\n$E=mc^2$", encoding="utf-8")
        captured = {}

        def fake_run(command, **kwargs):
            captured["command"] = command
            Path(command[3]).write_bytes(b"PK")
            return type("Completed", (), {"returncode": 0})()

        with patch("fireflyccw.writing.exporter.shutil.which", return_value="pandoc"), \
             patch("fireflyccw.writing.exporter.subprocess.run", side_effect=fake_run):
            result = export_document(self.root, "/formula.md", output_format="docx")
        self.assertEqual(result["engine_used"], "pandoc")
        self.assertEqual(Path(captured["command"][3]).parent, Path(result["host_path"]).parent)


class DocumentExportWebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu")
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="firefly-export-web-")
        self.root = Path(self.temporary.name)
        from fireflyccw.conversation.window import ConversationWindow
        from fireflyccw.smoke import OfflineModel
        self.window = ConversationWindow(
            root=self.root, model_factory=lambda mode: OfflineModel(),
            settings_path=self.root / ".env", settings_environ={},
        )
        self.bridge = self.window.bridge
        self.window.show()

    def tearDown(self):
        window = getattr(self, "window", None)
        if window is not None:
            window.shutdown()
            window.hide()
            window.close()
            window.deleteLater()
        from PySide6.QtCore import QCoreApplication, QEvent
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.window = None
        self.bridge = None
        self.temporary.cleanup()

    def until(self, predicate, seconds=15):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.fail("Timed out waiting for WebEngine state")

    def js(self, code):
        from PySide6.QtCore import QEventLoop, QTimer
        loop, results = QEventLoop(), []
        self.window.view.page().runJavaScript(code, lambda value: (results.append(value), loop.quit()))
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        self.assertTrue(results, "WebEngine JavaScript callback timed out")
        return results[0]

    def test_real_export_dialog_preview_visibility_and_result(self):
        self.bridge.switchMode("writing")
        self.bridge.newConversation()
        project = self.bridge.active_project
        files_root = self.window.review.store(project).files_root
        files_root.mkdir(parents=True, exist_ok=True)
        (files_root / "chapter.md").write_text("# 第一章\n\n正文", encoding="utf-8")
        self.bridge.review_bridge.context_changed()
        self.until(lambda: self.js("Boolean(window.fireflyUIState && window.workspaceUI)"))
        self.js("window.__exportErrors=[]; window.addEventListener('error', e => __exportErrors.push(e.message));")
        self.js("document.getElementById('explorer-toggle').click()")
        self.until(lambda: self.js("!document.getElementById('workspace-explorer').hidden"))
        self.js("document.getElementById('explorer-export').click()")
        self.until(lambda: self.js("document.getElementById('export-dialog').open"))
        self.until(lambda: "单篇导出" in (self.js("document.getElementById('export-preview').textContent") or ""))
        self.assertEqual(self.js("document.getElementById('export-engine').hidden"), False)
        self.js("document.getElementById('export-format').value='pdf';"
                "document.getElementById('export-format').dispatchEvent(new Event('change'))")
        self.assertTrue(self.js("document.getElementById('export-engine').hidden"))
        self.js("document.getElementById('export-format').value='docx';"
                "document.getElementById('export-format').dispatchEvent(new Event('change'))")
        self.assertFalse(self.js("document.getElementById('export-engine').hidden"))
        self.js("document.getElementById('export-submit').click()")
        self.until(lambda: self.js("document.getElementById('export-submit').disabled"))
        self.until(lambda: self.js("!document.getElementById('export-result').hidden"), seconds=30)
        self.assertEqual(self.js("document.getElementById('export-submit').disabled"), False)
        self.assertEqual(self.js("document.getElementById('export-save-as').disabled"), False)
        self.assertEqual(self.js("window.__exportErrors.length"), 0)
        exports = list((files_root / "exports").glob("*.docx"))
        self.assertEqual(len(exports), 1)

        self.js("document.getElementById('export-dialog').close(); document.getElementById('explorer-export').click()")
        self.until(lambda: self.js("document.getElementById('export-dialog').open"))
        self.js("document.getElementById('export-engine').value='pandoc'")
        with patch("fireflyccw.review.bridge.export_document", side_effect=ValueError("测试导出失败")):
            self.js("document.getElementById('export-submit').click()")
            self.until(lambda: "测试导出失败" in (self.js("document.getElementById('export-status').textContent") or ""))
        self.assertFalse(self.js("document.getElementById('export-submit').disabled"))
        self.assertFalse(self.js("document.getElementById('export-save-as').disabled"))


if __name__ == "__main__":
    unittest.main()
