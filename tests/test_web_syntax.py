"""Every shipped front-end script must parse; a JS syntax error otherwise only
shows up as a hung WebEngine window in the GUI tests."""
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
