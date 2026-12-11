"""Assistant language: persona clause, reasoning translation and tool labels."""

import hashlib

import pytest
from langchain_core.messages import AIMessage

from fireflyccw import i18n
from fireflyccw.character.firefly.voice_core import (
    build_chat_persona_core,
    build_companion_persona_core,
)
from fireflyccw.screen_companion import _bubble_prompt, _screen_prompt
from fireflyccw.thinking import tool_label, translate_reasoning_to_chinese

CHAT_PERSONA_SHA256 = "071d445633c5ba6b95696f0dd61e5a25841c4f4bb1fe23b68e9d7af9d22e0f36"
COMPANION_PERSONA_SHA256 = "071d445633c5ba6b95696f0dd61e5a25841c4f4bb1fe23b68e9d7af9d22e0f36"
RUNTIME_CHAT_PROMPT_SHA256 = "87b69c6e2d9e1b0d1134c0f58d4b3ee52d235b15814d193dab4629a9100b5ed5"
SCREEN_PROMPT_SHA256 = "6390a6a840e5464eee6084b70956d0377d6bab6e6064961c8f6707357d201f07"
BUBBLE_PROMPT_SHA256 = "1f1ac8cd2114b0e771ecf56ad3bf7bbbe6ade73cb52fdcdcbf33fe886bf04b69"

ENGLISH_REASONING = (
    "Target request requires retrieving the paper and checking the experimental "
    "results carefully before answering the user."
)


@pytest.fixture(autouse=True)
def _no_tutor_settings(tmp_path, monkeypatch):
    """The golden prompt hashes must not depend on a user's tutor settings."""
    from fireflyccw.tutor import prompt as tutor_prompt

    monkeypatch.setattr(tutor_prompt, "TUTOR_SETTINGS_PATH", tmp_path / "absent.json")


@pytest.fixture(autouse=True)
def _isolate_language():
    saved = i18n._language
    saved_catalog = i18n._catalog
    saved_missing = list(i18n._missing)
    saved_seen = set(i18n._missing_seen)
    yield
    i18n._language = saved
    i18n._catalog = saved_catalog
    i18n._missing[:] = saved_missing
    i18n._missing_seen.clear()
    i18n._missing_seen.update(saved_seen)


def test_persona_follows_language():
    i18n.set_language("zh-CN")
    zh_chat = build_chat_persona_core()
    zh_companion = build_companion_persona_core()
    assert "默认始终用中文回复" in zh_chat
    assert "默认始终用中文回复" in zh_companion

    i18n.set_language("en-US")
    en_chat = build_chat_persona_core()
    en_companion = build_companion_persona_core()
    assert "默认始终用中文回复" not in en_chat
    assert "默认始终用中文回复" not in en_companion
    assert "language the user writes in" in en_chat
    assert "language the user writes in" in en_companion


def test_reasoning_translation_skipped_in_english():
    class FakeModel:
        def __init__(self):
            self.calls = 0

        def invoke(self, messages):
            self.calls += 1
            return AIMessage(content="<thinking>译文</thinking>")

    i18n.set_language("en-US")
    model = FakeModel()
    assert translate_reasoning_to_chinese(model, ENGLISH_REASONING) is None
    assert model.calls == 0


def test_tool_label_localised():
    i18n.set_language("zh-CN")
    assert tool_label("web_search") == "联网搜索"
    assert tool_label("no_such_tool") == "执行工具"

    i18n.set_language("en-US")
    assert tool_label("web_search") == "Web search"
    assert tool_label("run_command") == "Run terminal command"
    assert tool_label("no_such_tool") == "Run tool"


def test_zh_persona_unchanged():
    i18n.set_language("zh-CN")
    assert hashlib.sha256(build_chat_persona_core().encode("utf-8")).hexdigest() == CHAT_PERSONA_SHA256
    assert hashlib.sha256(build_companion_persona_core().encode("utf-8")).hexdigest() == COMPANION_PERSONA_SHA256


def test_companion_prompt_follows_language():
    i18n.set_language("zh-CN")
    assert "默认始终用中文回复" in _screen_prompt()
    assert "默认始终用中文回复" in _bubble_prompt()

    i18n.set_language("en-US")
    screen = _screen_prompt()
    bubble = _bubble_prompt()
    assert "中文回复" not in screen
    assert "中文回复" not in bubble
    assert "language the user writes in" in screen
    assert "language the user writes in" in bubble


def test_runtime_prompt_follows_language():
    i18n.set_language("zh-CN")
    from fireflyccw import runtime

    i18n.set_language("en-US")
    prompt = runtime.PROMPTS["chat"]
    assert "language the user writes in" in prompt
    assert "默认始终用中文回复" not in prompt
    assert "中文回复" not in prompt


def test_runtime_prompt_zh_unchanged():
    i18n.set_language("zh-CN")
    from fireflyccw import runtime

    assert (
        hashlib.sha256(runtime.PROMPTS["chat"].encode("utf-8")).hexdigest()
        == RUNTIME_CHAT_PROMPT_SHA256
    )
    assert "如输出推理或思考过程，使用中文。" in runtime.PROMPTS["code"]

    i18n.set_language("en-US")
    en_code = runtime.PROMPTS["code"]
    assert "如输出推理或思考过程，使用中文。" not in en_code
    assert "if you output reasoning or a thinking process, use English." in en_code


def test_zh_screen_prompts_unchanged():
    i18n.set_language("zh-CN")
    assert hashlib.sha256(_screen_prompt().encode("utf-8")).hexdigest() == SCREEN_PROMPT_SHA256
    assert hashlib.sha256(_bubble_prompt().encode("utf-8")).hexdigest() == BUBBLE_PROMPT_SHA256
