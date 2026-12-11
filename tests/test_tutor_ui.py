from pathlib import Path

WEB_DIR = Path(__file__).resolve().parents[1] / "src" / "fireflyccw" / "conversation" / "web"


def test_chat_settings_has_the_tutor_group():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    section = html.split('id="chat-settings"', 1)[1]
    assert 'id="tutor-enabled"' in section
    assert 'id="tutor-prompt"' in section
    assert 'id="tutor-save"' in section
    assert section.index('id="tutor-prompt"') < section.index('id="chat-memory-stats"')


def test_app_js_loads_and_saves_tutor_settings():
    js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    assert "channel.objects.tutor" in js
    assert "tutorBridge.save(" in js


def test_tutor_editor_shows_a_counter_and_reports_a_failed_load():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="tutor-counter"' in html
    js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    assert "updateTutorCounter()" in js
    load = js.split("function loadTutorSettings() {", 1)[1].split("\n}", 1)[0]
    assert "读取家教设定失败。" in load


def test_tutor_prompt_is_not_silently_truncated_by_the_textarea():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    section = html.split('id="chat-settings"', 1)[1]
    textarea = section.split('id="tutor-prompt"', 1)[1].split("</textarea>", 1)[0]
    # A maxlength would cut an over-long paste without telling the user.
    assert "maxlength" not in textarea


def test_tutor_save_rejects_an_over_long_prompt_in_the_ui():
    js = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    from fireflyccw.tutor.store import MAX_PROMPT_CHARS

    assert f"TUTOR_MAX_CHARS = {MAX_PROMPT_CHARS}" in js
    handler = js.split("tutorBridge.save(enabled, prompt, raw => {", 1)[1].split("  });", 1)[0]
    assert "prompt.length > TUTOR_MAX_CHARS" in js
    # A rejected save must leave the editor alone and only report the error.
    failure = handler.split("payload.ok === false", 1)[1].split("return;", 1)[0]
    assert "applyTutorPayload" not in failure
    assert "setTutorStatus(" in failure
