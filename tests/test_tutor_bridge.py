import json
import os

import pytest

from fireflyccw.tutor.bridge import TutorBridge
from fireflyccw.tutor.store import MAX_PROMPT_CHARS, TutorSettings, load_settings, save_settings


def test_load_returns_current_settings(tmp_path):
    save_settings(TutorSettings(enabled=True, prompt="hi"), path=tmp_path / "t.json")
    bridge = TutorBridge(None, path=tmp_path / "t.json")
    payload = json.loads(bridge.load())
    assert payload == {"ok": True, "enabled": True, "prompt": "hi", "message": ""}


def test_save_persists_and_reports_ok(tmp_path):
    bridge = TutorBridge(None, path=tmp_path / "t.json")
    payload = json.loads(bridge.save(True, "教中文"))
    assert payload["ok"] is True
    assert load_settings(tmp_path / "t.json").prompt == "教中文"


def test_save_rejects_overlong_prompt(tmp_path):
    bridge = TutorBridge(None, path=tmp_path / "t.json")
    payload = json.loads(bridge.save(True, "x" * (MAX_PROMPT_CHARS + 1)))
    assert payload["ok"] is False
    assert payload["message"]


def test_save_rejects_non_bool_flag(tmp_path):
    bridge = TutorBridge(None, path=tmp_path / "t.json")
    assert json.loads(bridge.save("yes", "x"))["ok"] is False


def test_overlong_message_follows_the_ui_language(tmp_path):
    from fireflyccw import i18n

    i18n.set_language("en-US")
    try:
        bridge = TutorBridge(None, path=tmp_path / "t.json")
        payload = json.loads(bridge.save(True, "x" * (MAX_PROMPT_CHARS + 1)))
    finally:
        i18n.set_language("zh-CN")
    assert payload["ok"] is False
    assert payload["message"] == (
        "The tutor instruction may be at most 20000 characters."
    )


def test_save_reports_a_missing_directory_as_an_error(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")
    bridge = TutorBridge(None, path=blocked / "tutor-settings.json")
    payload = json.loads(bridge.save(True, "hi"))
    assert payload["ok"] is False
    assert payload["message"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_save_reports_an_unwritable_directory_as_an_error(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.mkdir()
    blocked.chmod(0o500)
    try:
        bridge = TutorBridge(None, path=blocked / "tutor-settings.json")
        payload = json.loads(bridge.save(True, "hi"))
    finally:
        blocked.chmod(0o700)
    assert payload["ok"] is False
    assert payload["message"]
