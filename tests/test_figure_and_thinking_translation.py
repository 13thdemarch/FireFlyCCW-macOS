import base64
import hashlib
import io
import json
import unittest
from email.message import Message
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import threading
from unittest.mock import Mock, patch
from urllib.response import addinfourl

from langchain_core.messages import AIMessage, HumanMessage
from PySide6.QtCore import QCoreApplication

from fireflyccw.api_profiles import ApiProfiles
from fireflyccw.conversation.store import ConversationStore
from fireflyccw.conversation.window import ConversationBridge, RequestWorker
from fireflyccw.smoke import OfflineModel
from fireflyccw.thinking import (
    needs_chinese_translation, tool_step, translate_reasoning_to_chinese,
)
from fireflyccw.writing import fulltext as ft


def make_pdf(*pages):
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        ("<< /Type /Pages /Kids [" + " ".join(f"{4 + 2*i} 0 R" for i in range(len(pages)))
         + f"] /Count {len(pages)} >>").encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, text in enumerate(pages):
        stream = f"BT /F1 10 Tf 50 740 Td ({text}) Tj ET".encode("ascii")
        objects += [
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1600 800] "
             f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2*i} 0 R >>").encode(),
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream",
        ]
    data, offsets = bytearray(b"%PDF-1.4\n"), [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(data)
    data += f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode()
    data += b"".join(f"{offset:010} 00000 n \n".encode() for offset in offsets[1:])
    data += (f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n").encode()
    return bytes(data)


class TranslationTests(unittest.TestCase):
    def test_detection_and_translation(self):
        self.assertTrue(needs_chinese_translation("Target request requires retrieving the paper and checking the experimental results carefully."))
        self.assertFalse(needs_chinese_translation("请检查 SynCom、MPC 和 BLEU 指标，保持原文术语。"))
        self.assertFalse(needs_chinese_translation(""))
        self.assertFalse(needs_chinese_translation("short English"))

        class Model:
            def invoke(self, messages):
                self.messages = messages
                return AIMessage(content="<think>ignored</think><reasoning>这是译文</reasoning>", usage_metadata={
                    "input_tokens": 2, "output_tokens": 3, "total_tokens": 5,
                })

        usage = []
        model = Model()
        translated = translate_reasoning_to_chinese(
            model, "Target request requires retrieving the paper and checking the experimental results carefully.",
            on_usage=lambda **value: usage.append(value),
        )
        self.assertEqual(translated, "这是译文")
        self.assertEqual(len(model.messages), 1)
        self.assertIsInstance(model.messages[0], HumanMessage)
        self.assertIn("<reasoning>", model.messages[0].content)
        self.assertEqual(usage[0]["source"], "thinking_translate")
        self.assertIsNone(translate_reasoning_to_chinese(OfflineModel(), "Target request requires retrieving the paper and checking results."))

        class EchoEnglish:
            def invoke(self, messages):
                return AIMessage(content="Target request requires retrieving the paper and checking the experimental results carefully.")

        self.assertIsNone(translate_reasoning_to_chinese(
            EchoEnglish(), "Target request requires retrieving the paper and checking the experimental results carefully.",
        ))

        class Broken:
            def invoke(self, messages):
                raise RuntimeError("provider unavailable")

        self.assertIsNone(translate_reasoning_to_chinese(Broken(), "Target request requires retrieving the paper and checking the experimental results carefully."))


class StoreAndFigureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_store_update_and_bridge_figure_endpoint(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = ConversationStore(root)
            key = store.create("chat")
            assistant = store.append(key, "assistant", "reply", thinking={"reasoning": "English reasoning " * 4})
            updated = {"reasoning": "中文推理", "steps": [], "duration_ms": 1}
            self.assertTrue(store.update_thinking(key, assistant, updated))
            self.assertEqual(store.messages(key)[-1]["thinking"]["reasoning"], "中文推理")
            figure_dir = root / "figures"
            figure_dir.mkdir()
            figure_id = hashlib.sha256(b"figure").hexdigest()[:32] + ".png"
            (figure_dir / figure_id).write_bytes(b"\x89PNG\r\n\x1a\nbytes")
            bridge = ConversationBridge(None, root=root, model_factory=lambda mode: OfflineModel())
            try:
                result = json.loads(bridge.getFigure(figure_id))
                self.assertTrue(result["ok"])
                self.assertTrue(result["data_url"].startswith("data:image/png;base64,"))
                for bad in ("../" + figure_id, "f" * 31 + ".png", "f" * 32 + ".jpg", "missing.png"):
                    self.assertFalse(json.loads(bridge.getFigure(bad))["ok"])
            finally:
                bridge.stop_memory()
                bridge.store.close()
                store.close()

    def test_background_translation_emits_and_persists_on_bridge(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)

            class Model:
                def invoke(self, messages):
                    return AIMessage(content="这是后台译文")

            bridge = ConversationBridge(None, root=root, model_factory=lambda mode, **kwargs: Model())
            key = bridge.store.create("chat")
            user_id = bridge.store.append(key, "user", "请回答")
            bridge.live = {
                "conversation_id": key, "message_id": user_id,
                "reasoning": "Target request requires retrieving the paper and checking the experimental results carefully.",
                "steps": [], "duration_ms": 1,
            }
            translate_jobs, memory_jobs = [], []
            bridge.translate_queue.submit = lambda function, *args, **kwargs: translate_jobs.append((function, args, kwargs))
            bridge.memory_queue.submit = lambda function, *args, **kwargs: memory_jobs.append((function, args, kwargs))
            bridge.publish = Mock()
            bridge.result(key, user_id, "answer", "")
            self.assertEqual(len(translate_jobs), 1)
            worker, args, kwargs = translate_jobs[0]
            self.assertEqual(worker.__name__, "_translate_thinking")
            self.assertFalse(any(job[0].__name__ == "_translate_thinking" for job in memory_jobs))
            thread = threading.Thread(target=worker, args=args, kwargs=kwargs)
            thread.start()
            thread.join()
            for _ in range(20):
                self.app.processEvents()
                if bridge.store.messages(key)[-1]["thinking"]["reasoning"] == "这是后台译文":
                    break
            self.assertEqual(bridge.store.messages(key)[-1]["thinking"]["reasoning"], "这是后台译文")
            bridge.publish.assert_called()
            bridge.stop_memory()
            bridge.store.close()

    def test_fast_sibling_translation_and_fallback(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile_path = root / "api-settings.json"
            profile_path.write_text(json.dumps({
                "version": 3,
                "profiles": [{
                    "id": "p1",
                    "name": "Main API",
                    "values": {
                        "FIREFLY_PROVIDER": "openai",
                        "OPENAI_API_KEY": "sk-test",
                        "OPENAI_BASE_URL": "https://api.example.com/v1",
                        "FIREFLY_OPENAI_SYSTEM_ROLE": "system",
                    },
                    "models": [
                        {"id": "claude-opus-5-5-high", "context_window": 200000, "context_source": "api"},
                        {"id": "deepseek-v4.1-flash@workbuddy-native-cn", "context_window": 128000, "context_source": "api"},
                        {"id": "deepseek-v4.1-flash@workbuddy-native-global", "context_window": 128000, "context_source": "api"},
                        {"id": "gemini-4-hydrogen-xhigh", "context_window": 256000, "context_source": "api"},
                    ],
                }],
                "selections": {
                    "chat": {"profile_id": "p1", "model": "gemini-4-hydrogen-xhigh"},
                    "writing": {"profile_id": "p1", "model": "deepseek-v4.1-flash@workbuddy-native-cn"},
                },
            }), encoding="utf-8")
            profiles = ApiProfiles(path=profile_path, environ={})
            fast_chat = profiles.fast_translation_settings("chat")
            self.assertIsNotNone(fast_chat)
            self.assertEqual(fast_chat["FIREFLY_MODEL"], "deepseek-v4.1-flash@workbuddy-native-cn")
            self.assertIsNone(profiles.fast_translation_settings("writing"))

            calls = []

            class FastModel:
                model_name = "deepseek-v4.1-flash@workbuddy-native-cn"

                def invoke(self, messages):
                    return AIMessage(content="快速模型译文")

            class BrokenFastModel:
                model_name = "deepseek-v4.1-flash@workbuddy-native-cn"

                def invoke(self, messages):
                    raise TimeoutError("fast timed out")

            class SlowModel:
                model_name = "gemini-4-hydrogen-xhigh"

                def invoke(self, messages):
                    return AIMessage(content="主模型兜底译文")

            fail_fast = False

            def factory(mode, **kwargs):
                calls.append((mode, kwargs.get("settings", {}).get("FIREFLY_MODEL") if kwargs.get("settings") else None, kwargs.get("timeout")))
                if kwargs.get("settings"):
                    return BrokenFastModel() if fail_fast else FastModel()
                return SlowModel()

            bridge = ConversationBridge(None, root=root, model_factory=factory)
            bridge.api_profiles = profiles
            bridge.publish = Mock()
            try:
                key = bridge.store.create("chat")
                msg_id = bridge.store.append(
                    key, "assistant", "answer",
                    thinking={"reasoning": "Target request requires retrieving the paper and checking the experimental results carefully.", "steps": [], "duration_ms": 1},
                )
                item = bridge.store.get(key)
                bridge._translate_thinking(item, msg_id, {"reasoning": "Target request requires retrieving the paper and checking the experimental results carefully.", "steps": [], "duration_ms": 1})
                for _ in range(20):
                    self.app.processEvents()
                    if bridge.store.messages(key)[-1]["thinking"]["reasoning"] == "快速模型译文":
                        break
                self.assertEqual(bridge.store.messages(key)[-1]["thinking"]["reasoning"], "快速模型译文")
                self.assertEqual(calls, [("chat", "deepseek-v4.1-flash@workbuddy-native-cn", 25)])

                calls.clear()
                fail_fast = True
                bridge._translate_thinking(item, msg_id, {"reasoning": "Target request requires retrieving the paper and checking the experimental results carefully.", "steps": [], "duration_ms": 1})
                for _ in range(20):
                    self.app.processEvents()
                    if bridge.store.messages(key)[-1]["thinking"]["reasoning"] == "主模型兜底译文":
                        break
                self.assertEqual(bridge.store.messages(key)[-1]["thinking"]["reasoning"], "主模型兜底译文")
                self.assertEqual(calls, [
                    ("chat", "deepseek-v4.1-flash@workbuddy-native-cn", 25),
                    ("chat", None, 90),
                ])
            finally:
                bridge.stop_memory()
                bridge.store.close()

    def test_render_execute_and_multimodal_tool(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            files, figures, cache = base / "files", base / "figures", base / "cache"
            files.mkdir()
            pdf = files / "paper.pdf"
            pdf.write_bytes(make_pdf("Figure 1: architecture diagram", "Results Table 1"))
            png, total, width, full_height = ft.render_pdf_page_image(pdf, 1)
            self.assertTrue(png.startswith(b"\x89PNG"))
            self.assertEqual(total, 2)
            self.assertGreater(width, 0)
            for region in ("top", "middle", "bottom"):
                cropped = ft.render_pdf_page_image(pdf, 1, region=region)
                self.assertLess(cropped[3], full_height)
            result = ft.execute_view_pdf_page(
                file_path="paper.pdf", files_root=files, figures_dir=figures,
                caption="图 1 [架构](x)",
            )
            self.assertTrue(result["ok"])
            self.assertRegex(result["figure_id"], r"^[0-9a-f]{32}\.png$")
            self.assertEqual(result["embed_url"], "firefly-figure://" + result["figure_id"])
            self.assertTrue((figures / result["figure_id"]).is_file())
            self.assertIn("firefly-figure://", result["markdown_embed"])
            tool = ft.view_pdf_page_tool(files, cache_dir=cache, figures_dir=figures)
            blocks = tool.invoke({"page": 1, "file_path": "paper.pdf"})
            self.assertEqual([block["type"] for block in blocks], ["text", "image"])
            self.assertEqual(blocks[1]["mime_type"], "image/png")
            self.assertTrue(base64.b64decode(blocks[1]["base64"]).startswith(b"\x89PNG"))
            self.assertEqual(tool_step({"name": "view_pdf_page", "args": {"file_path": "paper.pdf", "page": 1}})["label"], "查看论文图表")

    def test_attachment_pdf_handles_filename_fallback_and_safety(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            attachments = base / "attachments" / "session"
            attachments.mkdir(parents=True)
            old = attachments / "old.pdf"
            latest = attachments / "latest.pdf"
            old.write_bytes(make_pdf("old"))
            latest.write_bytes(make_pdf("latest"))
            records = [
                {"id": "old", "name": "same.pdf", "stored_name": old.name,
                 "path": str(old), "attachments_dir": str(attachments)},
                {"id": "latest", "name": "same.pdf", "stored_name": latest.name,
                 "path": str(latest), "attachments_dir": str(attachments)},
            ]
            explicit = ft.execute_view_pdf_page(
                page=1, file_path="attachment:latest", files_root=None,
                attachment_pdfs=records, figures_dir=base / "figures",
            )
            self.assertTrue(explicit["ok"])
            self.assertEqual(explicit["source_label"], "附件: same.pdf")
            fallback = ft.execute_view_pdf_page(
                page=1, file_path="same.pdf", files_root=None,
                attachment_pdfs=records, figures_dir=base / "figures",
            )
            self.assertTrue(fallback["ok"])
            self.assertEqual(fallback["source_label"], "附件: same.pdf")
            self.assertEqual(fallback["figure_id"], explicit["figure_id"])
            self.assertTrue((base / "figures" / fallback["figure_id"]).is_file())
            dotted = attachments / "paper..v2.pdf"
            dotted.write_bytes(make_pdf("dotted"))
            dotted_res = ft.execute_view_pdf_page(
                page=1, file_path="paper..v2.pdf", files_root=None,
                attachment_pdfs=[{
                    "id": "dot1", "name": "paper..v2.pdf", "stored_name": dotted.name,
                    "path": str(dotted), "attachments_dir": str(attachments),
                }], figures_dir=base / "figures",
            )
            self.assertTrue(dotted_res["ok"])
            for bad in ("attachment:../x", "attachment:a/b", "attachment:a\\b",
                        "attachment:" + "a" * 65, "../same.pdf", "other:name.pdf"):
                result = ft.execute_view_pdf_page(
                    page=1, file_path=bad, files_root=None,
                    attachment_pdfs=records, figures_dir=base / "figures",
                )
                self.assertFalse(result["ok"], bad)
            result = ft.execute_view_pdf_page(
                page=1, files_root=None, attachment_pdfs=records, allow_online=False,
            )
            self.assertFalse(result["ok"])
            self.assertIn("attachment:<id>", result["message"])
            outside = base / "outside.pdf"
            outside.write_bytes(make_pdf("outside"))
            link = attachments / "link.pdf"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                pass
            else:
                result = ft.execute_view_pdf_page(
                    page=1, file_path="attachment:link", files_root=None,
                    attachment_pdfs=[{
                        "id": "link", "name": "link.pdf", "stored_name": link.name,
                        "path": str(link), "attachments_dir": str(attachments),
                    }], figures_dir=base / "figures",
                )
                self.assertFalse(result["ok"])

    def test_historical_attachment_handle_is_added_to_request(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            captured = {}

            class Agent:
                def stream(self, payload, config, stream_mode):
                    captured["content"] = payload["messages"][0].content
                    return iter(())

            class Context:
                def __enter__(self):
                    return Agent(), {}

                def __exit__(self, *args):
                    return False

            def fake_open_agent(*args, **kwargs):
                captured["attachments"] = kwargs["attachment_pdfs"]
                return Context()

            worker = RequestWorker(
                {"id": "session", "mode": "chat"}, "第二轮查看原图", OfflineModel(), root, None,
                message_id=2, attachments=[], conversation_attachments=[{
                    "id": "pdf_1", "name": "论文.pdf", "stored_name": "pdf_1_论文.pdf",
                }],
            )
            with patch("fireflyccw.conversation.window.open_agent", fake_open_agent):
                text, error = worker._request(None)
            self.assertEqual(error, "")
            self.assertIn('"file_path": "attachment:pdf_1"', captured["content"])
            self.assertEqual(captured["attachments"][0]["id"], "pdf_1")

    def test_cached_online_pdf_does_not_download(self):
        with TemporaryDirectory() as tmp:
            base, cache = Path(tmp), Path(tmp) / "cache"
            cache.mkdir()
            digest = hashlib.sha256(b"url:https://papers.example.org/paper.pdf").hexdigest()
            (cache / f"{digest}.pdf").write_bytes(make_pdf("Figure 2"))
            cfg = {"enabled": True, "openalex": {"api_key": ""}, "crossref": {"mailto": ""}}
            with patch.object(ft, "_download_bytes", side_effect=AssertionError("network")):
                result = ft.execute_view_pdf_page(
                    pdf_url="https://papers.example.org/paper.pdf", cache_dir=cache,
                    figures_dir=base / "figures", config=cfg,
                )
            self.assertTrue(result["ok"])
            self.assertTrue(result["cached"])

    def test_frontend_figure_url_is_strict(self):
        markdown = Path("src/fireflyccw/conversation/web/markdown.js").read_text(encoding="utf-8")
        app = Path("src/fireflyccw/conversation/web/app.js").read_text(encoding="utf-8")
        self.assertIn("const FIGURE_URL = /^firefly-figure:", markdown)
        self.assertIn("fireflyHydrateFigures", markdown)
        self.assertIn("function isStandaloneFigure", markdown)
        self.assertIn("figure-lightbox", app)
        for script in ("markdown.js", "app.js"):
            subprocess.run(
                ["node", "--check", f"src/fireflyccw/conversation/web/{script}"],
                check=True, capture_output=True, text=True,
            )


if __name__ == "__main__":
    unittest.main()
