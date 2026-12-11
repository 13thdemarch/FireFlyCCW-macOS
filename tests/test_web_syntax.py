"""Shipped front-end scripts and their base font stack.

A JS syntax error otherwise only shows up as a hung WebEngine window in the GUI
tests, and a CJK-first font stack silently degrades Vietnamese rendering.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

WEB_DIR = Path("src/fireflyccw/conversation/web")
SCRIPTS = sorted(path.name for path in WEB_DIR.glob("*.js"))


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to parse the web scripts")
@pytest.mark.parametrize("script", SCRIPTS)
def test_web_script_parses(script: str) -> None:
    completed = subprocess.run(
        ["node", "--check", str(WEB_DIR / script)],
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_body_font_prefers_a_latin_system_face_over_cjk_only_families() -> None:
    """Vietnamese stacked tone marks (ế, ữ) look broken in PingFang SC at UI
    sizes, so body text must resolve to the platform Latin face first and only
    fall back to the CJK families that actually ship Chinese coverage."""
    css = (WEB_DIR / "style.css").read_text(encoding="utf-8")
    body = next(
        line for line in css.splitlines() if "font: var(--body)" in line
    )
    stack = [part.strip().strip('",') for part in body.split(',')]
    latin = ("-apple-system", "Segoe UI")
    cjk = ("PingFang SC", "Microsoft YaHei")
    assert any(name in stack for name in latin)
    assert all(stack.index(name) < min(stack.index(cjk_name) for cjk_name in cjk if cjk_name in stack)
               for name in latin if name in stack)


def test_memory_governance_row_wraps_instead_of_overflowing() -> None:
    """The Chat-mode memory governance row holds six actions; at the settings
    drawer width English labels are longer than Chinese, so both the row and the
    action group must wrap instead of spilling past the panel edge."""
    css = (WEB_DIR / "memory.css").read_text(encoding="utf-8")
    rules = [block for block in css.split("}") if block.strip()]
    governance = next(block for block in rules if block.lstrip().startswith(".chat-memory-governance-row{"))
    actions = next(block for block in rules if block.lstrip().startswith(".chat-memory-action-group{"))
    assert "flex-wrap:wrap" in governance
    assert "flex-wrap:wrap" in actions


def test_preference_select_sizes_to_its_longest_option() -> None:
    """Settings rows use the custom .ff-select control; a fixed 184 px wrapper
    cut English labels down to "Moderately natural (…)", so the wrapper must
    hug its trigger and the row must wrap on narrow drawers."""
    css = (WEB_DIR / "style.css").read_text(encoding="utf-8")
    rules = [block for block in css.split("}") if block.strip()]
    row = next(block for block in rules if block.lstrip().startswith(".preference-row {"))
    wrapper = next(
        block for block in rules if block.lstrip().startswith(".preference-row .ff-select {")
    )
    trigger = next(
        block for block in rules
        if block.lstrip().startswith(".preference-row .ff-select-trigger {")
    )
    assert "flex-wrap: wrap" in row
    assert "width: max-content" in wrapper
    assert "min-width: 184px" in wrapper
    assert "max-width: 100%" in wrapper
    assert "width: auto" in trigger


def test_memory_governance_row_fits_its_six_buttons_on_one_line() -> None:
    """At the settings drawer width the six governance buttons are 584 px with
    6 px side padding and a 4 px gap; at 7 px and 5 px they measured 601 px
    against a 589 px group, so "Full screen" dropped onto a lonely second row."""
    css = (WEB_DIR / "memory.css").read_text(encoding="utf-8")
    rules = [block for block in css.split("}") if block.strip()]
    group = next(
        block for block in rules
        if block.lstrip().startswith(".chat-memory-view-controls,.chat-memory-action-group{")
    )
    compact = " ".join(css.split())
    actions = next(
        block for block in rules
        if block.lstrip().startswith(".chat-memory-action-group{")
    )
    assert "gap:4px" in group
    assert "flex-wrap:wrap" in actions
    assert ".chat-memory-controls button{padding:4px 6px;white-space:nowrap}" in compact
