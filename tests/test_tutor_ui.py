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


def test_tutor_prompt_is_length_capped_in_the_ui():
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    section = html.split('id="chat-settings"', 1)[1]
    textarea = section.split('id="tutor-prompt"', 1)[1].split("</textarea>", 1)[0]
    assert 'maxlength="20000"' in textarea
