"""String-as-key translation for FireFlyCCW's UI.

Chinese strings are the translation keys; the English catalog maps each key to
its English rendering. A value of ``""`` marks a string that is intentionally
identical in both languages (brand names, model IDs, ...). Missing keys fall
back to the Chinese source and are recorded by :func:`missing` so the catalog
can be completed later.
"""

from __future__ import annotations

import configparser
import json
import re
from pathlib import Path

SUPPORTED = ("zh-CN", "en-US")
DEFAULT_LANGUAGE = "zh-CN"

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

_language = DEFAULT_LANGUAGE
_catalog: dict[str, str] | None = None
_missing: list[str] = []
_missing_seen: set[str] = set()


def _catalog_path() -> Path:
    """Return the catalog file for the current (non-default) language."""
    return Path(__file__).with_name("en-US.json")


def _load_catalog() -> dict[str, str]:
    global _catalog
    if _catalog is None:
        _catalog = _read_catalog() if _language == "en-US" else {}
    return _catalog


def _read_catalog() -> dict[str, str]:
    try:
        raw = json.loads(_catalog_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(key): str(value) for key, value in raw.items()}


def set_language(code: str) -> None:
    """Switch the active language, falling back to the default when unsupported."""
    global _language, _catalog
    _language = code if code in SUPPORTED else DEFAULT_LANGUAGE
    # Always drop the cache so a replaced catalog file (or a monkeypatched
    # _catalog_path) is picked up on the next lookup.
    _catalog = None


def current_language() -> str:
    return _language


def saved_language(path: str | Path) -> str:
    """Read ``ui_language`` from a QSettings INI file without constructing Qt.

    Native chrome is built before :class:`PreferencesBridge` exists, so the
    startup path reads the same ``preferences.ini`` file directly. Missing,
    unreadable or unsupported values fall back to the default language.
    """
    parser = configparser.RawConfigParser()
    try:
        parser.read(path, encoding="utf-8")
        value = parser.get("General", "ui_language", fallback=None)
    except (OSError, UnicodeError, configparser.Error):
        return DEFAULT_LANGUAGE
    return value if value in SUPPORTED else DEFAULT_LANGUAGE


def apply_saved_language(path: str | Path) -> str:
    """Set the active language from the persisted preference and return it."""
    set_language(saved_language(path))
    return current_language()


def catalog() -> dict[str, str]:
    """Return a copy of the loaded catalog; ``{}`` in Chinese mode."""
    return dict(_load_catalog())


def _substitute(text: str, params: dict[str, object]) -> str:
    if not params:
        return text

    def replace(match: re.Match[str]) -> str:
        key = match.group(1)
        return str(params[key]) if key in params else match.group(0)

    return _PLACEHOLDER_RE.sub(replace, text)


def tr(text: str, /, **params: object) -> str:
    """Translate ``text`` into the active language, substituting known params."""
    translated = _load_catalog().get(text)
    if translated is None:
        # Misses are only meaningful while an actual catalog is consulted;
        # identity lookups in Chinese mode must not pollute the report.
        if (
            _language == "en-US"
            and _CJK_RE.search(text)
            and text not in _missing_seen
        ):
            _missing_seen.add(text)
            _missing.append(text)
        translated = text
    elif translated == "":
        translated = text
    return _substitute(translated, params)


def missing() -> tuple[str, ...]:
    """Return unique Chinese sources looked up but absent from the catalog."""
    return tuple(_missing)


def reset_missing() -> None:
    _missing.clear()
    _missing_seen.clear()
