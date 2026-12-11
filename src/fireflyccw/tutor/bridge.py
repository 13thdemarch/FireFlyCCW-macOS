"""Expose the tutor settings to the web layer over QWebChannel."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, Slot

from ..i18n import tr

from .store import load_settings, save_settings, store_path, TutorSettings


class TutorBridge(QObject):
    """Load and save the tutor switch and prompt from the settings panel."""

    def __init__(self, parent, *, path: Path | None = None):
        super().__init__(parent)
        self.path = Path(path) if path is not None else store_path()

    def _payload(self, *, ok: bool, settings: TutorSettings, message: str = "") -> str:
        return json.dumps(
            {
                "ok": ok,
                "enabled": settings.enabled,
                "prompt": settings.prompt,
                "message": message,
            },
            ensure_ascii=False,
        )

    @Slot(result=str)
    def load(self) -> str:
        settings = load_settings(self.path)
        return self._payload(ok=True, settings=settings)

    @Slot(bool, str, result=str)
    def save(self, enabled: bool, prompt: str) -> str:
        current = load_settings(self.path)
        if not isinstance(enabled, bool):
            return self._payload(
                ok=False,
                settings=current,
                message=tr("家教设定保存参数无效。"),
            )
        settings = TutorSettings(enabled=enabled, prompt=str(prompt or ""))
        try:
            save_settings(settings, self.path)
        except (ValueError, OSError) as error:
            return self._payload(ok=False, settings=current, message=str(error))
        return self._payload(ok=True, settings=settings)
