"""Persist the tutor switch and the user's tutoring instruction."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from ..api_profiles import data_paths

MAX_PROMPT_CHARS = 20000


@dataclass(eq=True)
class TutorSettings:
    enabled: bool = False
    prompt: str = ""


def store_path(environ: Mapping[str, str] | None = None) -> Path:
    """Return the settings file, mirroring the other ``.fireflycw`` files."""
    return data_paths(environ)[1] / "tutor-settings.json"


def load_settings(path: Path | None = None) -> TutorSettings:
    """Read the settings; any corruption falls back to the disabled default."""
    target = Path(path) if path is not None else store_path()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return TutorSettings()
    if not isinstance(raw, dict):
        return TutorSettings()
    enabled = raw.get("enabled")
    prompt = raw.get("prompt")
    return TutorSettings(
        enabled=enabled if isinstance(enabled, bool) else False,
        prompt=prompt if isinstance(prompt, str) else "",
    )


def save_settings(settings: TutorSettings, path: Path | None = None) -> None:
    """Write the settings, refusing a prompt longer than ``MAX_PROMPT_CHARS``."""
    if len(settings.prompt) > MAX_PROMPT_CHARS:
        raise ValueError(
            f"tutor prompt is longer than {MAX_PROMPT_CHARS} characters"
        )
    target = Path(path) if path is not None else store_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"enabled": bool(settings.enabled), "prompt": settings.prompt}
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
