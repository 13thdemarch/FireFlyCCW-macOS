"""The Settings language switch and the boot-time translation gate."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "fireflyccw" / "conversation" / "web"
CHECK = ROOT / "tests" / "i18n_switch_check.cjs"


@pytest.fixture(scope="module")
def index_html():
    return (WEB / "index.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def app_js():
    return (WEB / "app.js").read_text(encoding="utf-8")


def _function_body(source: str, name: str) -> str:
    """Return the source of one top-level function, without the next one."""
    start = source.index(f"function {name}(")
    following = source.find("\nfunction ", start + 1)
    return source[start:] if following == -1 else source[start:following]


def test_settings_has_the_language_select(index_html):
    assert 'id="ui-language"' in index_html
    select = re.search(
        r'<select\b[^>]*\bid="ui-language"[^>]*>(.*?)</select>',
        index_html,
        re.S,
    )
    assert select, "no <select id=\"ui-language\">"
    options = select.group(1)
    assert 'value="zh-CN"' in options
    assert 'value="en-US"' in options


def test_transcript_container_is_a_skip_zone(index_html):
    section = re.search(r'<section\b[^>]*\bid="messages"[^>]*>', index_html)
    assert section, 'no <section id="messages">'
    assert "data-i18n-skip" in section.group(0)


def test_boot_gates_the_page_on_the_catalog(app_js):
    assert "i18nCatalog" in app_js
    assert "FlyI18n.setCatalog" in app_js
    assert re.search(r"setTimeout\(" + r"[\s\S]{0,400}?,\s*3000\)", app_js), \
        "no 3 s boot fallback"
    assert "document.documentElement.hidden = false" in app_js


def test_page_starts_hidden_until_translations_apply(index_html):
    assert re.search(r"<html\b[^>]*\bhidden\b", index_html), \
        "the page must start hidden to avoid a flash of the wrong language"


def test_apply_preferences_reads_the_language(app_js):
    body = _function_body(app_js, "applyPreferences")
    assert "ui_language" in body
    assert '$("ui-language")' in body


def test_language_select_persists_the_preference(app_js):
    assert 'setValue("ui_language"' in app_js


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed for the i18n switch checks")
def test_transcript_skip_zone_behaviour():
    result = subprocess.run(
        [shutil.which("node"), str(CHECK)],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS i18n switch" in result.stdout
