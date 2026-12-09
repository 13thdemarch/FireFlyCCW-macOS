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

ENGLISH_REASONING = (
    "Target request requires retrieving the paper and checking the experimental "
    "results carefully before answering the user."
)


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
