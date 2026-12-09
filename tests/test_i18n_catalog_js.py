"""Every user-visible Chinese literal in the swept scripts goes through the runtime.

The JS modules compose their own copy (status lines, dialogs, aria labels), so
the HTML catalogue scan cannot see it. ``tests.i18n_scan`` tokenises each
script and reports CJK literals that are not directly inside ``FlyI18n.t(...)``
(or an alias bound to it). Literals that are deliberately untranslatable are
marked ``// i18n: keep`` on their own line with a short reason.
"""

import json
import re
from pathlib import Path

import pytest

from tests.i18n_scan import format_report, scan_js_file, scan_js_source


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "fireflyccw" / "conversation" / "web"
CATALOG = ROOT / "src" / "fireflyccw" / "i18n" / "en-US.json"

# Task 6 sweeps the chat surface; Tasks 7 and 8 extend this tuple.
SWEPT = (
    "app.js",
    "turn-nav.js",
    "ui-controls.js",
    "markdown.js",
    "model-picker.js",
    "usage.js",
    "ui-widgets.js",
    "memory.js",
    "reading.js",
    "novel.js",
    "code.js",
    "review.js",
    "workspace.js",
    "emoji-picker.js",
)

# Product identifiers (model ids, tool names) that must never be translated.
ALLOWLIST = frozenset()


def catalog():
    return json.loads(CATALOG.read_text(encoding="utf-8"))


KEEP_ANNOTATION = re.compile(r"// i18n: keep \((?:[^()]|\([^()]*\))*\)\s*$")


def test_keep_annotations_end_the_line_and_swallow_no_code():
    """A trailing ``// i18n: keep`` must be the whole tail of its line.

    The sweep once produced ``…forEach // i18n: keep(([label, value]) => …)``,
    which comments out the callback instead of annotating it.
    """
    bad = []
    for name in SWEPT:
        for number, line in enumerate((WEB / name).read_text(encoding="utf-8").splitlines(), 1):
            if "// i18n: keep" in line and not KEEP_ANNOTATION.search(line):
                bad.append(f"{name}:{number}: {line.strip()}")
    assert not bad, "keep annotation swallows code:\n" + "\n".join(bad)


def test_workspace_audit_callbacks_are_live_code():
    source = (WEB / "workspace.js").read_text(encoding="utf-8")
    assert 'forEach(([label, value]) => summaryEl.append(' in source
    assert 'issues.map((i, n) => (n + 1) + ". "' in source


def test_swept_scripts_have_no_untranslated_chinese_literals():
    results = [scan_js_file(WEB / name, ALLOWLIST) for name in SWEPT]
    offenders = [literal for result in results for literal in result.offenders]
    assert sum(result.total for result in results) > 0, "scanner found no CJK literals at all"
    assert not offenders, "untranslated CJK literals:\n" + format_report(results)


def missing_catalog_entries(results, entries):
    """Translated keys without a catalogue entry, CJK or not.

    Completeness is deliberately independent of the CJK filter: a source string
    like ``"{label}：{model}"`` carries Chinese punctuation but no Han character,
    so it still has to be present in ``en-US.json``.
    """
    missing = []
    for result in results:
        for literal in result.translated:
            if literal.has_substitution:
                missing.append(
                    f"{literal.path}:{literal.line}: template with interpolation must be "
                    f"composed with FlyI18n.t(key, params): {literal.text!r}"
                )
            elif literal.text not in entries:
                missing.append(f"{literal.path}:{literal.line}: {literal.text!r}")
    return missing


def test_translated_literals_have_catalog_entries():
    missing = missing_catalog_entries(
        [scan_js_file(WEB / name, ALLOWLIST) for name in SWEPT],
        catalog(),
    )
    preview = "\n".join(missing[:30])
    hidden = len(missing) - 30
    if hidden > 0:
        preview += f"\n... and {hidden} more"
    assert not missing, "translated literals missing from en-US.json:\n" + preview


def test_non_cjk_keys_translate_to_ascii_punctuation():
    entries = catalog()
    for key in ("{action} {name}", "{label}：{model}", "{source}：{message}"):
        value = entries[key]
        assert "：" not in value and "，" not in value, f"{key!r} keeps Chinese punctuation: {value!r}"


def test_non_cjk_key_missing_from_catalog_is_reported():
    result = _source_scan(
        "const t = FlyI18n.t;\n"
        'const a = t("{label}：{model}", { label: "x", model: "y" });\n'
    )
    assert [literal.text for literal in result.translated] == ["{label}：{model}"]
    assert missing_catalog_entries([result], {}) == [
        "sample.js:2: '{label}：{model}'"
    ]


def _source_scan(source, allowlist=ALLOWLIST, aliases=()):
    return scan_js_source(source, "sample.js", allowlist, aliases)


def test_scanner_flags_untranslated_and_classifies_wrapped_literals():
    result = _source_scan(
        'const a = "未翻译";\n'
        'const b = FlyI18n.t("已翻译");\n'
        'const c = "保留"; // i18n: keep\n'
        'const d = "模型 ID"; // allowlisted product id\n'
        'const e = FlyI18n.t("外层 {n}", { detail: "内层" });\n',
        allowlist=frozenset({"模型 ID"}),
    )
    assert {literal.text for literal in result.offenders} == {"未翻译", "内层"}
    assert {literal.text for literal in result.translated} == {"已翻译", "外层 {n}"}
    assert [literal.text for literal in result.kept] == ["保留"]
    assert result.total == 6


def test_scanner_accepts_alias_bound_to_fly_i18n_t():
    result = _source_scan(
        "const t = window.FlyI18n.t;\n"
        'const a = t("别名");\n'
        'const b = t("带参数 {n}", { n: 1 });\n'
    )
    assert result.offenders == []
    assert {literal.text for literal in result.translated} == {"别名", "带参数 {n}"}


def test_scanner_detects_differently_named_alias_bound_to_fly_i18n_t():
    result = _source_scan(
        "const tr = FlyI18n.t;\n"
        'const a = tr("别名");\n'
        'const b = tr("另一个");\n'
    )
    assert result.offenders == []
    assert {literal.text for literal in result.translated} == {"别名", "另一个"}


def test_scanner_accepts_an_explicit_alias_name():
    result = _source_scan(
        "const tr = t;\n"
        'const a = tr("别名");\n',
        aliases=("tr",),
    )
    assert result.offenders == []
    assert [literal.text for literal in result.translated] == ["别名"]


def test_scanner_ignores_comments_regexes_and_ascii_literals():
    result = _source_scan(
        '// "注释里的中文"\n'
        "/* '块注释里的中文' */\n"
        'const re = /"[^"]+"/;\n'
        'const ascii = "plain";\n'
        'const quote = "he said \\"你好\\"";\n'
    )
    assert [literal.text for literal in result.offenders] == ["he said \\\"你好\\\""]


def test_scanner_reports_template_substitutions_as_untranslated_outside_t():
    result = _source_scan("const s = `${n} 项`;\n")
    assert len(result.offenders) == 1
    assert result.offenders[0].has_substitution
    assert result.offenders[0].text == " 项"


def test_scanner_translates_each_literal_inside_template_interpolation():
    result = _source_scan(
        "const t = FlyI18n.t;\n"
        "const s = `${t(\"内\")} 剩余 ${n} 项`;\n"
    )
    assert [literal.text for literal in result.translated] == ["内"]
    assert {literal.text for literal in result.offenders} == {" 剩余  项"}


def test_scanner_keeps_a_multiline_template_with_the_comment_above_it():
    result = _source_scan(
        "// i18n: keep product name\n"
        "const a = `第一行\n第二行`;\n"
    )
    assert result.offenders == []
    assert [literal.text for literal in result.kept] == ["第一行\n第二行"]


def test_scanner_rejects_concatenated_arguments_to_t():
    result = _source_scan(
        "const t = FlyI18n.t;\n"
        'const a = t("前缀" + value);\n'
        'const b = t(value + "后缀");\n'
        'const c = t("正常");\n'
        'const d = t("模板 {n}", { n: 1 });\n'
    )
    assert {literal.text for literal in result.offenders} == {"前缀", "后缀"}
    assert {literal.text for literal in result.concatenated} == {"前缀", "后缀"}
    assert {literal.text for literal in result.translated} == {"正常", "模板 {n}"}


def test_scanner_allowlist_and_keep_are_exact_opt_outs():
    result = _source_scan(
        'const a = "模型 ID";\n'
        'const b = "保留"; // i18n: keep\n'
        'const c = "仍然要翻译";\n',
        allowlist=frozenset({"模型 ID"}),
    )
    assert [literal.text for literal in result.allowlisted] == ["模型 ID"]
    assert [literal.text for literal in result.kept] == ["保留"]
    assert [literal.text for literal in result.offenders] == ["仍然要翻译"]
