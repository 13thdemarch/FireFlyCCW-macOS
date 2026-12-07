"""Real Qt attachment probes; generated inputs live only in temporary directories."""

import base64
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from langchain_core.messages import HumanMessage
from PySide6.QtCore import QThread, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPdfWriter
from PySide6.QtWidgets import QApplication
from unittest.mock import patch

from fireflyccw import runtime
from fireflyccw.conversation.attachments import message_content
from tests.test_review_agent import docx_bytes


def qt_application():
    if QApplication.instance() is None:
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    return QApplication.instance() or QApplication([])


def pdf_attachment(path):
    return {"name": path.name, "stored_name": path.name, "mime": "application/pdf"}


def thread_probe(path):
    """Run in a subprocess so a native Qt crash cannot abort the other tests."""
    app = qt_application()
    main_ident = threading.get_ident()

    class Reader(QThread):
        def run(self):
            self.ident = threading.get_ident()
            try:
                self.content = message_content("线程读取", [pdf_attachment(path)], path.parent)
            except Exception as exc:
                self.error = f"{type(exc).__name__}: {exc}"

    worker = Reader()
    worker.start()
    if not worker.wait(15000):
        os._exit(2)
    result = {
        "different_thread": worker.ident != main_ident,
        "error": getattr(worker, "error", None),
        "content": getattr(worker, "content", None),
    }
    app.processEvents()
    print(json.dumps(result, ensure_ascii=True))


class AttachmentPdfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        temporary = TemporaryDirectory(prefix="firefly-attachments-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def make_pdf(self, name="text.pdf", pages=3, *, graphics=False):
        path = self.root / name
        family = "Arial"
        if not graphics and family not in QFontDatabase.families():
            for candidate in (
                r"C:\Windows\Fonts\arial.ttf",
                r"C:\Windows\Fonts\segoeui.ttf",
                r"C:\Windows\Fonts\tahoma.ttf",
                r"C:\Windows\Fonts\calibri.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
            ):
                if Path(candidate).is_file():
                    font_id = QFontDatabase.addApplicationFont(candidate)
                    families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
                    if families:
                        family = families[0]
                        break
        if not graphics and family not in QFontDatabase.families():
            self._write_type1_pdf(path, pages)
            return path
        writer = QPdfWriter(str(path))
        # Coordinates and fonts must share a 72-dpi page, or text can be clipped.
        writer.setResolution(72)
        painter = QPainter(writer)
        self.assertTrue(painter.isActive())
        try:
            painter.setFont(QFont(family, 14))
            for index in range(1, pages + 1):
                if index > 1:
                    self.assertTrue(writer.newPage())
                if graphics:
                    painter.fillRect(40, 60, 150 + index * 10, 100, QColor("#287ca5"))
                    painter.drawEllipse(80, 200, 100, 70)
                else:
                    painter.drawText(40, 100, f"Firefly page {index}: real PDF text extraction.")
        finally:
            painter.end()
            del painter, writer
        return path

    @staticmethod
    def _write_type1_pdf(path, pages):
        objects = [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        ]
        kids = []
        for index in range(1, pages + 1):
            text = f"Firefly page {index}: real PDF text extraction."
            text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream = f"BT /F1 14 Tf 40 700 Td ({text}) Tj ET".encode("ascii")
            content_id = len(objects) + 1
            objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
            page_id = len(objects) + 1
            kids.append(f"{page_id} 0 R")
            objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                           f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >>".encode())
        objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {pages} >>".encode()
        output = bytearray(b"%PDF-1.4\n")
        offsets = [0]
        for number, obj in enumerate(objects, 1):
            offsets.append(len(output))
            output.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
        xref = len(output)
        output.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
        output.extend("".join(f"{offset:010d} 00000 n \n" for offset in offsets[1:]).encode())
        output.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
        path.write_bytes(output)

    def assert_no_file_blocks(self, value):
        if isinstance(value, dict):
            self.assertNotEqual(value.get("type"), "file", value)
            for item in value.values():
                self.assert_no_file_blocks(item)
        elif isinstance(value, list):
            for item in value:
                self.assert_no_file_blocks(item)

    def assert_text_pages(self, content, pages):
        self.assertIsInstance(content, list)
        self.assert_no_file_blocks(content)
        self.assertTrue(all(block["type"] == "text" for block in content))
        text = "\n".join(block["text"] for block in content)
        for index in range(1, pages + 1):
            self.assertIn(f"第 {index} 页", text)
            self.assertIn(f"Firefly page {index}: real PDF text extraction.", text)

    def test_chat_persona_and_no_daily_skill_prereading(self):
        prompt = runtime.PROMPTS["chat"]
        for phrase in ("流萤", "格拉默铁骑", "星核猎手", "失熵症", "温柔", "第一人称"):
            self.assertIn(phrase, prompt)
        self.assertRegex(prompt, r"日常[^。]*闲聊[^。]*不要读取 /skills/firefly")
        self.assertRegex(prompt, r"禁止[^。]*连续读取全部")
        skill = (Path(runtime.__file__).parent / "character/firefly/SKILL.md").read_text("utf-8")
        self.assertRegex(skill, r"日常对话无需读取[^。]*任何文件")
        self.assertIn("按需索引", skill)
        self.assertIn("精准读取一个对应文件", skill)
        self.assertNotRegex(skill, r"(?:必须|务必|需要|先|请)(?:按顺序|依次|顺序)读取")
        self.assertNotRegex(skill, r"(?:读取|预读)(?:全部|所有|以下)?\s*[7七]\s*个文件")
        for name in ("profile", "personality", "prompt", "interaction", "memory", "relations", "conflicts"):
            self.assertIn(f"`{name}.md`", skill)

    def test_multipage_pdf_extracts_numbered_text_and_serializes_without_file(self):
        path = self.make_pdf()
        content = message_content("阅读资料", [pdf_attachment(path)], self.root)
        self.assertEqual(content[0], {"type": "text", "text": "阅读资料"})
        self.assert_text_pages(content, 3)
        model = runtime.FireflyChatOpenAI(
            model="attachment-test", api_key="test-key",
            base_url="http://127.0.0.1:1/v1", use_responses_api=False,
        )
        payload = json.loads(json.dumps(model._get_request_payload([HumanMessage(content=content)])))
        self.assert_no_file_blocks(payload)
        self.assert_text_pages(payload["messages"][0]["content"], 3)

    def test_multipage_pdf_in_real_qthread(self):
        path = self.make_pdf(pages=4)
        result = subprocess.run(
            [sys.executable, "-c",
             "from pathlib import Path; import sys; "
             "from tests.test_attachments_pdf import thread_probe; thread_probe(Path(sys.argv[1]))",
             str(path)],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Cannot create children for a parent", result.stderr)
        self.assertNotIn("different thread", result.stderr)
        value = json.loads(result.stdout)
        self.assertTrue(value["different_thread"])
        self.assertIsNone(value["error"])
        self.assert_text_pages(value["content"], 4)

    def test_graphics_only_pdf_falls_back_to_real_png_pages(self):
        path = self.make_pdf("scan.pdf", pages=2, graphics=True)
        content = message_content("", [pdf_attachment(path)], self.root)
        self.assert_no_file_blocks(content)
        text = "\n".join(block["text"] for block in content if block["type"] == "text")
        self.assertIn("共 2 页", text)
        images = [block for block in content if block["type"] == "image"]
        self.assertEqual(len(images), 2)
        for block in images:
            self.assertEqual(set(block), {"type", "mime_type", "base64"})
            self.assertEqual(block["mime_type"], "image/png")
            data = base64.b64decode(block["base64"], validate=True)
            self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
            image = QImage.fromData(data)
            self.assertFalse(image.isNull())
            self.assertGreater(image.width(), 0)
            self.assertGreater(image.height(), 0)
        self.assertNotEqual(images[0]["base64"], images[1]["base64"])

    def test_corrupt_or_forged_pdf_has_chinese_value_error(self):
        for data in (b"%PDF-broken", b"This is not a PDF.", b""):
            with self.subTest(data=data):
                path = self.root / "broken.pdf"
                path.write_bytes(data)
                with self.assertRaises(ValueError) as raised:
                    message_content("读取", [pdf_attachment(path)], self.root)
                self.assertIn("broken.pdf", str(raised.exception))
                self.assertRegex(str(raised.exception), r"(?:无法加载|无效|不是有效|损坏)")

    def test_image_txt_and_docx_attachment_encoding(self):
        image_path = self.root / "image.png"
        image = QImage(20, 16, QImage.Format.Format_RGB32)
        image.fill(QColor("#28a580"))
        self.assertTrue(image.save(str(image_path), "PNG"))
        text = "普通附件编码检查。\n第二行文本。"
        (self.root / "note.txt").write_bytes(text.encode("utf-8-sig"))
        (self.root / "legacy.txt").write_bytes(text.encode("gb18030"))
        (self.root / "paper.docx").write_bytes(docx_bytes(["正文第一段", "正文第二段"]))
        items = [
            {"name": name, "stored_name": name, "mime": mime}
            for name, mime in (
                ("image.png", "image/png"), ("note.txt", "text/plain"),
                ("legacy.txt", "text/plain"),
                ("paper.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
            )
        ]
        content = message_content("附件", items, self.root)
        self.assert_no_file_blocks(content)
        self.assertEqual(len(content), 5)
        self.assertEqual(content[1]["type"], "image")
        self.assertEqual(content[1]["mime_type"], "image/png")
        self.assertEqual(base64.b64decode(content[1]["base64"], validate=True), image_path.read_bytes())
        for block in content[2:4]:
            self.assertEqual(block["type"], "text")
            self.assertTrue(block["text"].endswith(text))
            self.assertNotIn("\ufeff", block["text"])
        self.assertEqual(content[4]["type"], "text")
        self.assertIn("正文第一段\n\n正文第二段", content[4]["text"])

    def test_oversized_image_is_rejected_before_reading_bytes(self):
        path = self.root / "huge.png"
        path.write_bytes(b"placeholder")
        with (
            patch("fireflyccw.conversation.attachments.QImageReader") as reader_type,
            patch.object(Path, "read_bytes", side_effect=AssertionError("read_bytes called")),
        ):
            reader = reader_type.return_value
            reader.size.return_value = QSize(9000, 9000)
            reader.format.return_value = b"png"
            reader.canRead.return_value = True
            with self.assertRaises(ValueError):
                message_content(
                    "image", [{"name": "huge.png", "stored_name": "huge.png", "mime": "image/png"}],
                    self.root,
                )


if __name__ == "__main__":
    unittest.main()
