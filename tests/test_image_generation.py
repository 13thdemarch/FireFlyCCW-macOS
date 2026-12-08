"""Tests for image model selection, OpenAI-compatible image generation, and UI integration."""

from __future__ import annotations

import base64
import io
import json
import struct
import tempfile
import unittest
import urllib.error
import zlib
from pathlib import Path

from PySide6.QtCore import QBuffer, QCoreApplication, QEvent, QEventLoop, QIODevice, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from fireflyccw.api_profiles import ApiProfiles
from fireflyccw.conversation.window import ConversationWindow
from fireflyccw.image_gen import (
    FIREFLY_CHARACTER_ANCHOR,
    PNG_MAGIC,
    ImageGenerationError,
    _download_image_url,
    enhance_character_prompt,
    ensure_png_bytes,
    generate_image_bytes,
    image_generation_tool,
    save_figure_png,
)
from fireflyccw.settings import SettingsBridge
from fireflyccw.thinking import tool_step
from tests.test_thinking_window import OfflineModel


def _sample_image_bytes(fmt: str = "PNG") -> bytes:
    image = QImage(8, 8, QImage.Format.Format_RGBA8888)
    image.fill(QColor(92, 229, 194))
    buf = QBuffer()
    assert buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buf, fmt)
    data = bytes(buf.data())
    buf.close()
    return data


class _FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status

    def read(self, n: int = -1) -> bytes:
        return self._body if n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ImageGenUnitTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="firefly-imggen-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.settings = {
            "FIREFLY_PROVIDER": "openai",
            "OPENAI_BASE_URL": "http://127.0.0.1:17865/v1",
            "OPENAI_API_KEY": "sk-secret-key-never-echo",
            "FIREFLY_MODEL": "gpt-image-2",
        }

    def test_default_image_selection_prefers_gpt_image_2_and_keeps_compat(self):
        bridge = SettingsBridge(None, path=self.root / ".env", environ={})
        saved = json.loads(bridge.save(json.dumps({
            "name": "自用",
            "provider": "openai",
            "base_url": "http://127.0.0.1:17865/v1",
            "api_key": "sk-test-only",
            "system_role": "system",
            "models": [
                {"id": "gpt-6.1-sol", "context_window": 200000, "context_source": "api"},
                {"id": "gpt-image-2", "context_window": 128000, "context_source": "api"},
            ],
            "selections": {
                "chat": {"model": "gpt-6.1-sol"},
                "writing": {"model": "gpt-6.1-sol"},
            },
        })))
        self.assertTrue(saved["ok"], saved)
        pid = saved["profile_id"]

        # Automatically defaults to gpt-image-2 when present in catalog
        img_sel = bridge.profiles.image_selection()
        self.assertEqual(img_sel, {"profile_id": pid, "model": "gpt-image-2"})
        self.assertEqual(bridge.profiles.image_model_settings()["FIREFLY_MODEL"], "gpt-image-2")
        self.assertEqual(bridge.profiles.snapshot()["selections"]["image"], img_sel)

        # Explicit selection overrides default and persists across reload
        switched = json.loads(bridge.selectModel("image", pid, "gpt-6.1-sol"))
        self.assertTrue(switched["ok"], switched)
        reloaded = ApiProfiles(bridge.profiles.path, environ={})
        self.assertEqual(reloaded.image_selection(), {"profile_id": pid, "model": "gpt-6.1-sol"})

    def test_generate_image_b64_and_transient_retry(self):
        png = _sample_image_bytes("PNG")
        calls = []

        def opener(req, timeout=0):
            calls.append(req.full_url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    req.full_url, 502, "Bad Gateway", {},
                    io.BytesIO(b'{"error":{"message":"overloaded"}}'),
                )
            payload = {
                "data": [{
                    "b64_json": base64.b64encode(png).decode("ascii"),
                    "revised_prompt": "A glowing mint firefly kitten",
                }]
            }
            return _FakeHTTPResponse(json.dumps(payload).encode("utf-8"))

        out_png, revised = generate_image_bytes(
            "a cute kitten",
            settings=self.settings,
            size="16:9",
            retries=1,
            opener=opener,
            sleeper=lambda _: None,
        )
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0].endswith("/images/generations"))
        self.assertTrue(out_png.startswith(PNG_MAGIC))
        self.assertEqual(revised, "A glowing mint firefly kitten")

    def test_generate_image_url_jpeg_transcode_to_png(self):
        jpg = _sample_image_bytes("JPEG")
        self.assertFalse(jpg.startswith(PNG_MAGIC))

        def opener(req, timeout=0):
            if req.full_url.endswith("/images/generations"):
                return _FakeHTTPResponse(json.dumps({
                    "data": [{"url": "https://cdn.example.invalid/cat.jpg"}]
                }).encode("utf-8"))
            return _FakeHTTPResponse(jpg)

        out_png, _ = generate_image_bytes("cat", settings=self.settings, opener=opener, sleeper=lambda _: None)
        self.assertTrue(out_png.startswith(PNG_MAGIC))
        self.assertEqual(ensure_png_bytes(out_png), out_png)

    def test_fallback_to_chat_completions_when_images_endpoint_404(self):
        png = _sample_image_bytes("PNG")
        data_url = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        urls = []

        def opener(req, timeout=0):
            urls.append(req.full_url)
            if req.full_url.endswith("/images/generations"):
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))
            return _FakeHTTPResponse(json.dumps({
                "choices": [{"message": {"content": f"![cat]({data_url})"}}]
            }).encode("utf-8"))

        out_png, _ = generate_image_bytes("cat", settings=self.settings, opener=opener, sleeper=lambda _: None)
        self.assertTrue(out_png.startswith(PNG_MAGIC))
        self.assertEqual(len(urls), 2)
        self.assertTrue(urls[1].endswith("/chat/completions"))

    def test_error_never_leaks_api_key_and_rejects_anthropic(self):
        def opener(req, timeout=0):
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", {},
                io.BytesIO(b'{"error":{"message":"bad key sk-secret-key-never-echo"}}'),
            )

        with self.assertRaises(ImageGenerationError) as ctx:
            generate_image_bytes("cat", settings=self.settings, opener=opener, sleeper=lambda _: None)
        self.assertNotIn("sk-secret-key-never-echo", str(ctx.exception))
        self.assertIn("401", str(ctx.exception))

        with self.assertRaises(ImageGenerationError) as ctx2:
            generate_image_bytes("cat", settings={**self.settings, "FIREFLY_PROVIDER": "anthropic"})
        self.assertIn("OpenAI 兼容", str(ctx2.exception))

    def test_download_rejects_local_and_private_urls_including_redirects(self):
        opener = lambda req, timeout=0: self.fail("blocked URL reached opener")
        for url in (
            "http://127.0.0.1/image.png",
            "http://169.254.169.254/latest/meta-data/",
            "http://[::1]/image.png",
            "http://localhost/image.png",
            "file:///tmp/image.png",
        ):
            with self.subTest(url=url), self.assertRaises(ImageGenerationError):
                _download_image_url(url, timeout=1, opener=opener)

        class RedirectedResponse(_FakeHTTPResponse):
            def geturl(self):
                return "http://169.254.169.254/image.png"

        with self.assertRaises(ImageGenerationError):
            _download_image_url(
                "https://public.example/image.png",
                timeout=1,
                opener=lambda req, timeout=0: RedirectedResponse(b"image"),
            )

    def test_ensure_png_rejects_oversized_ihdr(self):
        def chunk(kind, payload):
            return (
                struct.pack(">I", len(payload))
                + kind
                + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
            )

        bomb = PNG_MAGIC + chunk(
            b"IHDR", struct.pack(">IIBBBBB", 20_000, 20_000, 8, 2, 0, 0, 0)
        ) + chunk(b"IEND", b"")
        with self.assertRaises(ImageGenerationError):
            ensure_png_bytes(bomb)

    def test_tool_redacts_sensitive_settings_provider_errors(self):
        secret = "sk-settings-provider-private"

        def settings_provider():
            raise RuntimeError(secret)

        tool = image_generation_tool(settings_provider, figures_dir=self.root / "figures")
        result = json.loads(tool.invoke({"prompt": "cat"}))
        self.assertFalse(result["ok"])
        self.assertNotIn(secret, json.dumps(result))

    def test_tool_saves_figure_and_optional_project_copy_and_thinking_label(self):
        png = _sample_image_bytes("PNG")

        def opener(req, timeout=0):
            return _FakeHTTPResponse(json.dumps({
                "data": [{"b64_json": base64.b64encode(png).decode("ascii")}]
            }).encode("utf-8"))

        figures_dir = self.root / "figures"
        project_files = self.root / "project_files"
        gen_tool = image_generation_tool(
            lambda: self.settings,
            figures_dir=figures_dir,
            project_files_dir=project_files,
            opener=opener,
            sleeper=lambda _: None,
        )
        result = json.loads(gen_tool.invoke({
            "prompt": "cute cat",
            "size": "1024x1024",
            "caption": "小猫插画",
            "save_to_project": True,
        }))
        self.assertTrue(result["ok"], result)
        self.assertRegex(result["figure_id"], r"^[0-9a-f]{32}\.png$")
        self.assertEqual(result["markdown"], f"![小猫插画](firefly-figure://{result['figure_id']})")
        self.assertTrue((figures_dir / result["figure_id"]).is_file())
        self.assertTrue((project_files / result["project_path"]).is_file())

        step = tool_step({"id": "c1", "name": "generate_image", "args": {"caption": "小猫插画", "prompt": "cat"}})
        self.assertEqual(step["label"], "绘制图像")
        self.assertEqual(step["detail"], "小猫插画")

    def test_firefly_prompt_anchor_and_multi_reference_fallback(self):
        # Firefly prompt locks face/eyes/hair/headband/clip while keeping outfit flexible.
        enhanced = enhance_character_prompt("雨夜窗边穿针织毛衣喝茶的流萤", "窗边待着的流萤")
        self.assertIn(FIREFLY_CHARACTER_ANCHOR, enhanced)
        self.assertIn("a softly filled turquoise oval with a rose rim", enhanced)
        self.assertIn("雨夜窗边穿针织毛衣喝茶的流萤", enhanced)
        self.assertEqual(enhance_character_prompt(enhanced, "流萤", subject="firefly"), enhanced)

        # Non-Firefly prompts stay untouched.
        self.assertEqual(enhance_character_prompt("A glowing mint firefly kitten"), "A glowing mint firefly kitten")
        self.assertEqual(enhance_character_prompt("transformer architecture diagram"), "transformer architecture diagram")

        # The canonical identity reference is preferred and only one file is uploaded.
        png = _sample_image_bytes("PNG")
        ref_dir = self.root / "character_ref"
        ref_dir.mkdir(parents=True, exist_ok=True)
        (ref_dir / "firefly_identity.png").write_bytes(png)
        (ref_dir / "firefly_face.png").write_bytes(png)
        (ref_dir / "firefly_face.jpg").write_bytes(png)
        (ref_dir / "firefly_full.jpg").write_bytes(png)

        requests_seen = []

        def opener_edits_ok(req, timeout=0):
            requests_seen.append((req.full_url, req.get_header("Content-type") or "", req.data or b""))
            return _FakeHTTPResponse(json.dumps({
                "data": [{"b64_json": base64.b64encode(png).decode("ascii")}]
            }).encode("utf-8"))

        gen_tool = image_generation_tool(
            lambda: self.settings,
            figures_dir=self.root / "figures",
            opener=opener_edits_ok,
            sleeper=lambda _: None,
        )
        res = json.loads(gen_tool.invoke({"prompt": "雨夜窗边待着", "caption": "窗边待着的流萤", "subject": "firefly"}))
        self.assertTrue(res["ok"], res)
        self.assertEqual(len(requests_seen), 1)
        self.assertTrue(requests_seen[0][0].endswith("/images/edits"))
        self.assertIn("multipart/form-data", requests_seen[0][1])
        self.assertIn(b'name="image"; filename="firefly_identity.png"', requests_seen[0][2])
        self.assertNotIn(b'filename="firefly_face.png"', requests_seen[0][2])
        self.assertNotIn(b'filename="firefly_face.jpg"', requests_seen[0][2])
        self.assertNotIn(b'filename="firefly_full.jpg"', requests_seen[0][2])

        # If edits is unsupported, the fallback must still contain the reference pixels.
        gen_urls = []
        b64_png = base64.b64encode(png).decode("ascii")

        def opener_edits_404(req, timeout=0):
            gen_urls.append(req.full_url)
            if req.full_url.endswith("/images/edits"):
                raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))
            content = json.loads(req.data)["messages"][0]["content"]
            self.assertEqual(content[1]["image_url"]["url"], "data:image/png;base64," + b64_png)
            return _FakeHTTPResponse(json.dumps({
                "choices": [{"message": {"content": [{"type": "image", "data": b64_png}]}}]
            }).encode("utf-8"))

        gen_tool2 = image_generation_tool(
            lambda: self.settings,
            figures_dir=self.root / "figures",
            opener=opener_edits_404,
            sleeper=lambda _: None,
        )
        res2 = json.loads(gen_tool2.invoke({"prompt": "雨夜窗边", "caption": "流萤", "subject": "firefly"}))
        self.assertTrue(res2["ok"], res2)
        self.assertEqual([u.rsplit("/", 2)[-2:] for u in gen_urls], [["images", "edits"], ["chat", "completions"]])


class ImageSettingsWebEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="firefly-img-ui-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.window = None

    def tearDown(self):
        window = getattr(self, "window", None)
        if window is not None:
            window.shutdown()
            window.hide()
            window.close()
            window.deleteLater()
        self.window = None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def js(self, code: str):
        box = []
        loop = QEventLoop()
        self.window.view.page().runJavaScript(code, lambda v: (box.append(v), loop.quit()))
        loop.exec()
        return box[0] if box else None

    def until(self, pred, seconds: float = 8.0):
        import time
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if pred():
                return
            loop = QEventLoop()
            QTimer.singleShot(25, loop.quit)
            loop.exec()
        self.fail("Timed out waiting for WebEngine condition")

    def test_image_model_tab_defaults_to_gpt_image_2_and_save_figure(self):
        self.window = ConversationWindow(
            root=self.root,
            model_factory=lambda mode: OfflineModel(),
            settings_path=self.root / ".env",
            settings_environ={},
        )
        saved = json.loads(self.window.settings.save(json.dumps({
            "name": "自用",
            "provider": "openai",
            "base_url": "http://127.0.0.1:17865/v1",
            "api_key": "sk-test-only",
            "system_role": "system",
            "models": [
                {"id": "gpt-6.1-sol", "context_window": 200000, "context_source": "api"},
                {"id": "gpt-image-2", "context_window": 128000, "context_source": "api"},
            ],
            "selections": {
                "chat": {"model": "gpt-6.1-sol"},
                "writing": {"model": "gpt-6.1-sol"},
            },
        })))
        pid = saved["profile_id"]
        self.window.show()
        self.until(lambda: self.js("Boolean(window.fireflyUIState)"))

        # Open API editor and switch to 生图模型 tab
        self.js("openSettings('models')")
        self.until(lambda: self.js("document.getElementById('settings-dialog').open"))
        self.js(f"openApiEditor('{pid}')")
        self.until(lambda: self.js("!document.getElementById('settings-form').hidden"))
        self.js("document.querySelector('[data-model-mode=\"image\"]').click()")
        self.until(lambda: self.js("document.getElementById('api-model').dataset.value === 'gpt-image-2'"))
        self.assertEqual(self.js("document.querySelector('[data-model-mode=\"image\"]').textContent"), "生图模型")

        # Save figure via bridge.saveFigure
        fig_id, _ = save_figure_png(_sample_image_bytes("PNG"), self.root / "figures")
        dest = self.root / "exported_cat.png"
        self.window.bridge.save_file_picker = lambda _name: str(dest)
        res = json.loads(self.window.bridge.saveFigure(fig_id))
        self.assertTrue(res["ok"], res)
        self.assertTrue(dest.is_file())
        self.assertTrue(dest.read_bytes().startswith(PNG_MAGIC))


if __name__ == "__main__":
    unittest.main()
