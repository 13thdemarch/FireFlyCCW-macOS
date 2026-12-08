import json

import pytest

from fireflyccw import i18n
from fireflyccw.preferences import DEFAULT_UI_LANGUAGE, PreferencesBridge


@pytest.fixture(autouse=True)
def _isolate_i18n_state():
    """Restore the module's process-global state around every test."""
    saved_language = i18n._language
    saved_catalog = i18n._catalog
    saved_missing = list(i18n._missing)
    saved_seen = set(i18n._missing_seen)
    yield
    i18n._language = saved_language
    i18n._catalog = saved_catalog
    i18n._missing[:] = saved_missing
    i18n._missing_seen.clear()
    i18n._missing_seen.update(saved_seen)


def test_ui_language_defaults_and_validates(tmp_path):
    bridge = PreferencesBridge(None, root=tmp_path)
    assert bridge.current()["ui_language"] == DEFAULT_UI_LANGUAGE
    assert json.loads(bridge.setValue("ui_language", "en-US"))["ok"] is True
    assert bridge.current()["ui_language"] == "en-US"
    assert json.loads(bridge.setValue("ui_language", "klingon"))["ok"] is False
    assert bridge.current()["ui_language"] == "en-US"   # unchanged on rejection


def test_catalog_payload_shape(tmp_path):
    bridge = PreferencesBridge(None, root=tmp_path)
    bridge.setValue("ui_language", "en-US")
    payload = json.loads(bridge.i18nCatalog())
    assert payload["language"] == "en-US" and isinstance(payload["catalog"], dict)


def test_catalog_is_empty_in_chinese_mode(tmp_path):
    bridge = PreferencesBridge(None, root=tmp_path)
    payload = json.loads(bridge.i18nCatalog())
    assert payload == {"language": "zh-CN", "catalog": {}}


def test_catalog_payload_serves_translations(tmp_path, monkeypatch):
    catalog_path = tmp_path / "en-US.json"
    catalog_path.write_text(
        json.dumps({"保存成功。": "Saved."}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(i18n, "_catalog_path", lambda: catalog_path)
    bridge = PreferencesBridge(None, root=tmp_path)
    bridge.setValue("ui_language", "en-US")
    payload = json.loads(bridge.i18nCatalog())
    assert payload["catalog"]["保存成功。"] == "Saved."
