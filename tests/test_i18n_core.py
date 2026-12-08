import json

from fireflyccw import i18n


def test_english_lookup_and_params(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "_catalog_path", lambda: tmp_path / "cat.json")
    (tmp_path / "cat.json").write_text(
        json.dumps(
            {
                "保存成功。": "Saved.",
                "已删除 {n} 项。": "Deleted {n} items.",
                "GPT-4o": "",
            }
        ),
        encoding="utf-8",
    )
    i18n.set_language("en-US")
    i18n.reset_missing()
    assert i18n.tr("保存成功。") == "Saved."
    assert i18n.tr("已删除 {n} 项。", n=3) == "Deleted 3 items."
    assert i18n.tr("GPT-4o") == "GPT-4o"  # "" = intentionally identical
    assert i18n.tr("没有翻译的句子") == "没有翻译的句子"  # miss returns source
    assert i18n.missing() == ("没有翻译的句子",)  # miss is recorded, deduped


def test_placeholder_without_param_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "_catalog_path", lambda: tmp_path / "cat.json")
    (tmp_path / "cat.json").write_text(
        json.dumps({"已删除 {n} 项。": "Deleted {n} items."}),
        encoding="utf-8",
    )
    i18n.set_language("zh-CN")
    i18n.set_language("en-US")
    assert i18n.tr("已删除 {n} 项。") == "Deleted {n} items."
    assert i18n.tr("已删除 {n} 项。", other=1) == "Deleted {n} items."


def test_chinese_mode_is_identity(monkeypatch):
    i18n.set_language("zh-CN")
    assert i18n.tr("保存成功。", n=1) == "保存成功。"


def test_invalid_language_falls_back(monkeypatch):
    i18n.set_language("fr-FR")
    assert i18n.current_language() == "zh-CN"


def test_missing_catalog_file_degrades(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n, "_catalog_path", lambda: tmp_path / "absent.json")
    i18n.set_language("en-US")
    assert i18n.tr("仍然中文") == "仍然中文"
