"""The web translation runtime: behaviour checks and index.html wiring."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "tests" / "i18n_web_check.cjs"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is needed for the i18n web checks")
def test_web_translation_runtime_behaviour():
    result = subprocess.run(
        [shutil.which("node"), str(CHECK)],
        capture_output=True, text=True, encoding="utf-8", timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS i18n web runtime" in result.stdout


def test_index_loads_the_runtime_before_the_app_scripts():
    html = (ROOT / "src/fireflyccw/conversation/web/index.html").read_text(encoding="utf-8")
    scripts = re.findall(r'<script[^>]*\bsrc="([^"]+)"', html)
    assert "i18n.js" in scripts
    app_scripts = [name for name in scripts if not name.startswith("qrc:")]
    assert app_scripts[0] == "i18n.js", app_scripts
