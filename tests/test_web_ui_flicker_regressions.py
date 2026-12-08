from pathlib import Path


WEB = Path(__file__).parents[1] / "src" / "fireflyccw" / "conversation" / "web"


def test_webengine_surfaces_do_not_use_backdrop_filter():
    for name in ("style.css", "review.css", "memory.css"):
        source = (WEB / name).read_text(encoding="utf-8")
        assert "backdrop-filter" not in source


def test_preferences_guard_visual_theme_and_font_reapplication():
    source = (WEB / "app.js").read_text(encoding="utf-8")

    assert "let appliedPreferencesSnapshot = \"\";" in source
    assert "const themeChanged = snapshot !== appliedPreferencesSnapshot;" in source
    assert "if (themeChanged) {" in source
    assert "applyThemePalette(preferencesState);" in source
    assert "applyFontSize(preferencesState.font_size ?? 15);" in source
