import pytest

from fireflyccw.tutor.store import (
    MAX_PROMPT_CHARS,
    TutorSettings,
    load_settings,
    save_settings,
    store_path,
)


def test_round_trip(tmp_path):
    path = tmp_path / "tutor-settings.json"
    save_settings(TutorSettings(enabled=True, prompt="你是我中文老师"), path=path)
    loaded = load_settings(path)
    assert loaded.enabled is True
    assert loaded.prompt == "你是我中文老师"


def test_missing_file_is_disabled(tmp_path):
    loaded = load_settings(tmp_path / "absent.json")
    assert loaded == TutorSettings(enabled=False, prompt="")


def test_corrupt_file_is_disabled(tmp_path):
    path = tmp_path / "tutor-settings.json"
    path.write_text("{not json", encoding="utf-8")
    assert load_settings(path) == TutorSettings(enabled=False, prompt="")


def test_wrong_shapes_fall_back(tmp_path):
    path = tmp_path / "tutor-settings.json"
    path.write_text('{"enabled": "yes", "prompt": 5}', encoding="utf-8")
    assert load_settings(path) == TutorSettings(enabled=False, prompt="")


def test_save_rejects_overlong_prompt(tmp_path):
    with pytest.raises(ValueError):
        save_settings(
            TutorSettings(enabled=True, prompt="x" * (MAX_PROMPT_CHARS + 1)),
            path=tmp_path / "a.json",
        )


def test_store_path_follows_the_data_directory(tmp_path):
    assert store_path({"FIREFLY_DATA_DIR": str(tmp_path)}) == (
        tmp_path / ".fireflycw" / "tutor-settings.json"
    )


def test_store_path_defaults_under_the_home_directory(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("FIREFLY_DATA_DIR", raising=False)
    path = store_path()
    assert path.name == "tutor-settings.json"
    assert ".fireflycw" in path.parts
