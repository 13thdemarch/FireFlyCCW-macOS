"""Every user-visible Chinese literal in the swept scripts goes through the runtime.

The JS modules compose their own copy (status lines, dialogs, aria labels), so
the HTML catalogue scan cannot see it. ``tests.i18n_scan`` tokenises each
script and reports CJK literals that are not directly inside ``FlyI18n.t(...)``
(or an alias bound to it). Literals that are deliberately untranslatable are
marked ``// i18n: keep`` on their own line with a short reason.
"""

import json
from pathlib import Path

import pytest

from tests.i18n_scan import format_report, scan_js_file, scan_js_source


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "fireflyccw" / "conversation" / "web"
CATALOG = ROOT / "src" / "fireflyccw" / "i18n" / "en-US.json"

# Task 6 sweeps the chat surface; Tasks 7 and 8 extend this tuple.
SWEPT = ("app.js",)

# Product identifiers (model ids, tool names) that must never be translated.
ALLOWLIST = frozenset()


def catalog():
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def test_swept_scripts_have_no_untranslated_chinese_literals():
    results = [scan_js_file(WEB / name, ALLOWLIST) for name in SWEPT]
    offenders = [literal for result in results for literal in result.offenders]
    assert sum(result.total for result in results) > 0, "scanner found no CJK literals at all"
    assert not offenders, "untranslated CJK literals:\n" + format_report(results)


def test_translated_literals_have_catalog_entries():
    entries = catalog()
    missing = []
    for name in SWEPT:
        for literal in scan_js_file(WEB / name, ALLOWLIST).translated:
            if literal.has_substitution:
                missing.append(
                    f"{literal.path}:{literal.line}: template with interpolation must be "
                    f"composed with FlyI18n.t(key, params): {literal.text!r}"
                )
            elif literal.text not in entries:
                missing.append(f"{literal.path}:{literal.line}: {literal.text!r}")
    preview = "\n".join(missing[:30])
    hidden = len(missing) - 30
    if hidden > 0:
        preview += f"\n... and {hidden} more"
    assert not missing, "translated literals missing from en-US.json:\n" + preview


def _source_scan(source, allowlist=ALLOWLIST):
    return scan_js_source(source, "sample.js", allowlist)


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
