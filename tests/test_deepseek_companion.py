"""Focused regression tests for the DeepSeek screen-companion fixes."""

from __future__ import annotations

import asyncio
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage

import fireflyccw.runtime as runtime
from fireflyccw.api_profiles import ApiProfiles
from fireflyccw.screen_companion import (
    CompanionVisionUnsupportedError,
    DesktopInteractionSession,
    ForegroundInfo,
    ScreenCompanionController,
    analyze_screen_with_model,
    reply_in_bubble_with_model,
)
from fireflyccw.settings import SettingsWorker


class _Model:
    model_name = "deepseek-v4-pro"

    def __init__(self, replies, *, bind_replies=None):
        self.replies = list(replies)
        self.bind_replies = list(bind_replies or [])
        self.calls = []
        self.bind_calls = []

    def bind(self, **kwargs):
        self.bind_calls.append(kwargs)
        model = self

        class _Bound:
            def invoke(self, messages):
                model.calls.append(messages)
                return model.bind_replies.pop(0)

        return _Bound()

    def invoke(self, messages):
        self.calls.append(messages)
        return self.replies.pop(0)


class _ModelPage:
    def __init__(self, models):
        self.models = models

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self.models:
            raise StopAsyncIteration
        return self.models.pop(0)


class _AsyncOpenAI:
    page = None

    def __init__(self, **kwargs):
        self.models = self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def list(self):
        return self.page


class DeepSeekRuntimeTests(unittest.TestCase):
    def tearDown(self):
        with runtime._SCREEN_MODEL_LOCK:
            runtime._SCREEN_MODEL_CAPABILITIES.clear()
            runtime._SCREEN_MODEL_CACHE.clear()
            runtime._SCREEN_MODEL_KEYS.clear()

    def test_deepseek_capabilities_disable_json_object_by_default(self):
        self.assertFalse(runtime.screen_companion_capabilities(
            ("openai", "https://api.deepseek.com/v1", "deepseek-flash")
        )["response_format"])
        self.assertTrue(runtime.screen_companion_capabilities(
            ("openai", "https://api.deepseek.com/v1", "deepseek-flash")
        )["vision"])
        self.assertFalse(runtime.screen_companion_capabilities(
            ("openai", "https://api.deepseek.com/v1", "deepseek-v4-pro")
        )["vision"])
        self.assertFalse(runtime.screen_companion_capabilities(
            ("openai", "https://proxy.example/v1", "DeepSeek-V4-Pro")
        )["response_format"])
        self.assertTrue(runtime.screen_companion_capabilities(
            ("openai", "https://api.openai.com/v1", "gpt-6.1-sol")
        )["response_format"])

    def test_explicit_supports_vision_setting_overrides_default_vision_capability(self):
        settings = {
            "FIREFLY_PROVIDER": "openai",
            "OPENAI_BASE_URL": "https://api.deepseek.com/v1",
            "OPENAI_API_KEY": "test-key",
            "FIREFLY_MODEL": "deepseek-v4-pro",
            "FIREFLY_SUPPORTS_VISION": "true",
        }
        with patch.object(runtime, "make_model", return_value=SimpleNamespace(model_name="deepseek-v4-pro")):
            model = runtime.make_screen_companion_model(settings=settings)
        key = runtime.screen_companion_model_key(model)
        self.assertTrue(runtime.screen_companion_capabilities(key)["vision"])

    def test_screen_companion_model_requests_at_least_1024_tokens(self):
        settings = {
            "FIREFLY_PROVIDER": "openai",
            "OPENAI_BASE_URL": "https://api.deepseek.com/v1",
            "OPENAI_API_KEY": "test-key",
            "FIREFLY_MODEL": "deepseek-v4-pro",
        }
        with patch.object(runtime, "make_model", return_value=object()) as make_model:
            runtime.make_screen_companion_model(settings=settings)
        self.assertGreaterEqual(make_model.call_args.kwargs["max_tokens"], 1024)


class DeepSeekVisionTests(unittest.TestCase):
    def setUp(self):
        self.fg = ForegroundInfo(title="编辑器", process_name="code.exe")

    def test_unsupported_marker_in_content_raises_dedicated_error(self):
        model = _Model([AIMessage(content="[Unsupported Image]")])
        with patch("fireflyccw.runtime.screen_companion_model_key", return_value=("openai", "u", "deepseek-v4-pro")), \
             patch("fireflyccw.runtime.screen_companion_capabilities", return_value={"detail": True}):
            with self.assertRaises(CompanionVisionUnsupportedError):
                analyze_screen_with_model(b"jpeg", self.fg, model=model)

    def test_unsupported_marker_in_reasoning_content_raises_dedicated_error(self):
        response = AIMessage(content="", additional_kwargs={"reasoning_content": "用户发了一张图片但显示 [Unsupported Image]，无法查看。"})
        model = _Model([response])
        with patch("fireflyccw.runtime.screen_companion_model_key", return_value=("openai", "u", "deepseek-v4-pro")), \
             patch("fireflyccw.runtime.screen_companion_capabilities", return_value={"detail": True}):
            with self.assertRaises(CompanionVisionUnsupportedError):
                analyze_screen_with_model(b"jpeg", self.fg, model=model)

    def test_vision_input_error_is_converted_to_dedicated_error(self):
        model = MagicMock()
        model.model_name = "deepseek-v4-pro"
        model.invoke.side_effect = RuntimeError("This model does not support image input")
        with patch("fireflyccw.runtime.screen_companion_model_key", return_value=("openai", "u", "deepseek-v4-pro")), \
             patch("fireflyccw.runtime.screen_companion_capabilities", return_value={"detail": True}):
            with self.assertRaises(CompanionVisionUnsupportedError):
                analyze_screen_with_model(b"jpeg", self.fg, model=model)

    def test_manual_vision_failure_emits_clear_notice_without_ready_signal(self):
        controller = ScreenCompanionController(model_factory=lambda: None)
        notices, ready = [], []
        controller.notice.connect(notices.append)
        controller.interactionReady.connect(lambda *_: ready.append(True))
        err = CompanionVisionUnsupportedError("deepseek-v4-pro")
        controller._on_worker_failed(f"VISION_UNSUPPORTED:{err}", True)
        self.assertFalse(ready)
        self.assertTrue(notices)
        self.assertIn("deepseek-v4-pro", notices[-1])
        self.assertTrue("不支持" in notices[-1] and "视觉" in notices[-1])


class DeepSeekBubbleFallbackTests(unittest.TestCase):
    def session(self):
        return DesktopInteractionSession(topic="测试", observation="桌面", jpeg_bytes=b"jpeg")

    def test_json_mode_empty_or_whitespace_reply_falls_back_and_retries_same_turn(self):
        for empty in ("", "   "):
            with self.subTest(empty=repr(empty)):
                model = _Model(
                    replies=[AIMessage(content='{"message":"纯文本回复","mood":"smile"}')],
                    bind_replies=[AIMessage(content=empty)],
                )
                metrics = {}
                with patch("fireflyccw.runtime.screen_companion_model_key", return_value=("openai", "u", "gpt-4o")), \
                     patch("fireflyccw.runtime.screen_companion_capabilities", return_value={"response_format": True, "detail": True}), \
                     patch("fireflyccw.runtime.mark_screen_companion_capability") as mark:
                    result = reply_in_bubble_with_model(self.session(), model=model, metrics=metrics, jpeg_bytes=None)
                self.assertEqual(result["message"], "纯文本回复")
                self.assertTrue(metrics["fallback_used"])
                mark.assert_any_call(("openai", "u", "gpt-4o"), "response_format", False)
                self.assertEqual(len(model.calls), 2)

    def test_plain_text_reply_is_accepted_when_json_mode_is_disabled(self):
        model = _Model([AIMessage(content="直接回复，不需要 JSON")])
        with patch("fireflyccw.runtime.screen_companion_model_key", return_value=("openai", "u", "gpt-4o")), \
             patch("fireflyccw.runtime.screen_companion_capabilities", return_value={"response_format": False, "detail": True}):
            result = reply_in_bubble_with_model(self.session(), model=model, jpeg_bytes=None)
        self.assertEqual(result["message"], "直接回复，不需要 JSON")

    def test_empty_reply_without_json_mode_retries_without_images(self):
        model = _Model([AIMessage(content='{"message":"去掉图片后成功"}')])
        model.invoke = MagicMock(side_effect=[AIMessage(content=""), AIMessage(content='{"message":"去掉图片后成功"}')])
        metrics = {}
        with patch("fireflyccw.runtime.screen_companion_model_key", return_value=("anthropic", "u", "vision")), \
             patch("fireflyccw.runtime.screen_companion_capabilities", return_value={"response_format": False, "detail": True}):
            result = reply_in_bubble_with_model(self.session(), model=model, metrics=metrics, jpeg_bytes=b"jpeg")
        self.assertEqual(result["message"], "去掉图片后成功")
        self.assertTrue(metrics["fallback_used"])
        self.assertEqual(model.invoke.call_count, 2)

    def test_action_json_is_not_mistaken_for_empty_reply(self):
        model = _Model(
            [],
            bind_replies=[
                AIMessage(content='{"search_query":"DeepSeek 官方 API"}'),
                AIMessage(content='{"message":"查到了，flash 支持看图哦。","mood":"smile","quick_replies":["明白了"]}'),
            ],
        )
        metrics = {}
        usages = []
        with patch("fireflyccw.runtime.screen_companion_model_key", return_value=("openai", "u", "gpt-4o")), \
             patch("fireflyccw.runtime.screen_companion_capabilities", return_value={"response_format": True, "detail": True}):
            result = reply_in_bubble_with_model(
                self.session(),
                model=model,
                search_enabled=True,
                search_executor=lambda query: f"搜索结果：{query}",
                on_usage=lambda **kw: usages.append(kw),
                metrics=metrics,
                jpeg_bytes=None,
            )
        self.assertEqual(result["message"], "查到了，flash 支持看图哦。")
        self.assertFalse(metrics.get("fallback_used", False))
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(len(model.bind_calls), 2)
        self.assertEqual(len(usages), 2)


class DeepSeekApiProfileTests(unittest.TestCase):
    def profile_store(self, selections=None):
        profiles = ApiProfiles.__new__(ApiProfiles)
        profiles.data = {
            "version": 3,
            "profiles": [{
                "id": "p1",
                "name": "DeepSeek",
                "values": {
                    "FIREFLY_PROVIDER": "openai",
                    "OPENAI_BASE_URL": "https://api.deepseek.com/v1",
                    "OPENAI_API_KEY": "key",
                },
                "models": [
                    {"id": "deepseek-flash", "context_window": 64000, "context_source": "api", "supports_vision": True},
                    {"id": "deepseek-v4-pro", "context_window": 64000, "context_source": "api", "supports_vision": False},
                ],
            }],
            "selections": selections or {"chat": {"profile_id": "p1", "model": "deepseek-v4-pro"}, "writing": None},
        }
        return profiles

    def test_normalize_model_omits_absent_vision_and_preserves_boolean(self):
        self.assertEqual(
            ApiProfiles.normalize_model({"id": "legacy", "context_window": 1}),
            {"id": "legacy", "context_window": 1, "context_source": "manual"},
        )
        self.assertEqual(ApiProfiles.normalize_model({"id": "v", "supports_vision": True})["supports_vision"], True)
        self.assertEqual(ApiProfiles.normalize_model({"id": "t", "supports_vision": False})["supports_vision"], False)

    def test_merge_catalog_preserves_vision_and_manual_context(self):
        existing = [{"id": "deepseek-flash", "context_window": 123, "context_source": "manual", "supports_vision": True}]
        incoming = [{"id": "deepseek-flash", "context_window": 64000, "context_source": "api"}]
        merged = ApiProfiles.merge_catalog(existing, incoming)
        self.assertEqual(merged[0]["context_window"], 123)
        self.assertTrue(merged[0]["supports_vision"])

    def test_companion_auto_selects_vision_model_but_respects_explicit_selection(self):
        profiles = self.profile_store()
        self.assertEqual(profiles._model_selection("companion")["model"], "deepseek-flash")
        self.assertEqual(profiles.model_settings("companion")["FIREFLY_MODEL"], "deepseek-flash")
        profiles.data["selections"]["companion"] = {"profile_id": "p1", "model": "deepseek-v4-pro"}
        self.assertEqual(profiles.model_settings("companion")["FIREFLY_MODEL"], "deepseek-v4-pro")

    def test_fetch_models_extracts_modalities_and_omits_legacy_field(self):
        models = [
            SimpleNamespace(id="deepseek-flash", input_modalities=["text", "image"], model_dump=lambda: {"id": "deepseek-flash", "input_modalities": ["text", "image"]}),
            SimpleNamespace(id="deepseek-v4-pro", input_modalities=["text"], model_dump=lambda: {"id": "deepseek-v4-pro", "input_modalities": ["text"]}),
            SimpleNamespace(id="legacy-model", model_dump=lambda: {"id": "legacy-model"}),
        ]
        _AsyncOpenAI.page = _ModelPage(models)
        values = {"FIREFLY_PROVIDER": "openai", "OPENAI_API_KEY": "key", "OPENAI_BASE_URL": "https://api.deepseek.com/v1"}
        worker = SettingsWorker("models", values, None)
        fake_openai = SimpleNamespace(AsyncOpenAI=_AsyncOpenAI)
        with patch.dict(sys.modules, {"openai": fake_openai}):
            result = asyncio.run(worker.fetch_models())
        by_id = {item["id"]: item for item in result}
        self.assertTrue(by_id["deepseek-flash"]["supports_vision"])
        self.assertFalse(by_id["deepseek-v4-pro"]["supports_vision"])
        self.assertNotIn("supports_vision", by_id["legacy-model"])


if __name__ == "__main__":
    unittest.main()
