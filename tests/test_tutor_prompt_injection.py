import hashlib

import pytest

from fireflyccw import i18n, runtime, screen_companion
from fireflyccw.character.firefly.voice_core import build_chat_persona_core
from fireflyccw.tutor import prompt as tutor_prompt
from fireflyccw.tutor.store import TutorSettings, save_settings


@pytest.fixture(autouse=True)
def _chinese_ui():
    i18n.set_language("zh-CN")
    yield
    i18n.set_language("zh-CN")


def _enable(tmp_path, monkeypatch, prompt="教中文"):
    path = tmp_path / "tutor-settings.json"
    save_settings(TutorSettings(enabled=True, prompt=prompt), path=path)
    monkeypatch.setattr(tutor_prompt, "TUTOR_SETTINGS_PATH", path)
    return path


def test_chat_prompt_appends_block_when_enabled(tmp_path, monkeypatch):
    _enable(tmp_path, monkeypatch)
    chat = runtime._prompts()["chat"]
    assert chat.endswith("教中文")


def test_chat_prompt_has_no_block_when_disabled(tmp_path, monkeypatch):
    path = tmp_path / "tutor-settings.json"
    save_settings(TutorSettings(enabled=False, prompt="教中文"), path=path)
    monkeypatch.setattr(tutor_prompt, "TUTOR_SETTINGS_PATH", path)
    assert "【Tutor Mode】" not in runtime._prompts()["chat"]


CHAT_PERSONA_SHA256 = "071d445633c5ba6b95696f0dd61e5a25841c4f4bb1fe23b68e9d7af9d22e0f36"


def test_persona_and_boundaries_still_lead(tmp_path, monkeypatch):
    core = build_chat_persona_core()
    # Pin the core itself, otherwise the prefix check only proves nothing was prepended.
    assert hashlib.sha256(core.encode()).hexdigest() == CHAT_PERSONA_SHA256
    _enable(tmp_path, monkeypatch)
    chat = runtime._prompts()["chat"]
    assert chat.startswith(core)
    assert "【Tutor Mode】" in chat[len(core):]
    assert chat.rstrip().endswith("用户设定：教中文")


def test_screen_companion_prompt_is_unchanged(tmp_path, monkeypatch):
    _enable(tmp_path, monkeypatch)
    assert "【Tutor Mode】" not in screen_companion._screen_prompt()


def test_writing_and_code_prompts_are_unchanged(tmp_path, monkeypatch):
    _enable(tmp_path, monkeypatch)
    prompts = runtime._prompts()
    assert "【Tutor Mode】" not in prompts["code"]
    assert "【Tutor Mode】" not in prompts["writing"]
