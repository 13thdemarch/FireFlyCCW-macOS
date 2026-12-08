"""The web catalogue covers every static Chinese string in the main window.

The visible Chinese source strings *are* the catalogue keys: the runtime walks
text nodes and looks up their trimmed value, and attribute-only copy is opted in
with ``data-i18n-title`` / ``data-i18n-aria`` / ``data-i18n-placeholder``.
"""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "src" / "fireflyccw" / "conversation" / "web" / "index.html"
CATALOG = ROOT / "src" / "fireflyccw" / "i18n" / "en-US.json"

CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
SKIP_TAGS = {"script", "style", "code", "pre"}
VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "source", "track", "wbr",
}
# The runtime only translates these attributes; `alt` is not a supported slot.
ATTRIBUTE_FLAGS = {
    "title": "data-i18n-title",
    "aria-label": "data-i18n-aria",
    "placeholder": "data-i18n-placeholder",
}
# The three markers the runtime itself walks.
MARKERS = ("data-i18n-title", "data-i18n-aria", "data-i18n-placeholder")


def has_cjk(text):
    return bool(CJK.search(text or ""))


class _IndexScan(HTMLParser):
    """Collects visible text nodes and start-tag attributes from index.html."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.texts = []
        self.tags = []
        self._skip_depth = 0
        self._skip_stack = []

    def handle_starttag(self, tag, attrs):
        attributes = {name.lower(): (value or "") for name, value in attrs}
        if self._skip_depth == 0:
            self.tags.append((tag, attributes))
        if tag in SKIP_TAGS or "data-i18n-skip" in attributes:
            self._skip_depth += 1
            if tag not in VOID_TAGS:
                self._skip_stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if self._skip_depth == 0:
            self.tags.append((tag, {name.lower(): (value or "") for name, value in attrs}))

    def handle_endtag(self, tag):
        if self._skip_stack and self._skip_stack[-1] == tag:
            self._skip_stack.pop()
            self._skip_depth -= 1

    def handle_data(self, data):
        if self._skip_depth == 0:
            self.texts.append(data)


def scan_index():
    parser = _IndexScan()
    parser.feed(INDEX.read_text(encoding="utf-8"))
    parser.close()
    return parser


def text_keys(scan):
    keys = set()
    for text in scan.texts:
        trimmed = text.strip()
        if trimmed and has_cjk(trimmed):
            keys.add(trimmed)
    return keys


def attribute_entries(scan):
    """Every marker/attribute the runtime would translate: (tag, key)."""
    entries = []
    for tag, attrs in scan.tags:
        for dom_attribute, marker in ATTRIBUTE_FLAGS.items():
            if marker in attrs:
                key = attrs[marker].strip() or attrs.get(dom_attribute, "").strip()
                entries.append((tag, dom_attribute, key))
    return entries


def unmarked_visible_attributes(scan):
    """Visible Chinese attributes that the runtime would leave untranslated."""
    missing = []
    for tag, attrs in scan.tags:
        for dom_attribute, marker in ATTRIBUTE_FLAGS.items():
            value = attrs.get(dom_attribute, "")
            if has_cjk(value) and marker not in attrs:
                missing.append((tag, dom_attribute, value))
    return missing


def load_catalog():
    return json.loads(CATALOG.read_text(encoding="utf-8"))


def _no_duplicates(pairs):
    seen = set()
    for key, _value in pairs:
        if key in seen:
            raise ValueError(f"duplicate catalogue key: {key!r}")
        seen.add(key)
    return dict(pairs)


def test_catalog_is_utf8_json_without_duplicate_keys():
    json.loads(CATALOG.read_text(encoding="utf-8"), object_pairs_hook=_no_duplicates)


def test_every_visible_chinese_text_node_has_a_catalog_entry():
    catalog = load_catalog()
    missing = sorted(key for key in text_keys(scan_index()) if key not in catalog)
    assert not missing, "missing text keys:\n" + "\n".join(missing[:20])


def test_every_marked_attribute_has_a_catalog_entry():
    catalog = load_catalog()
    missing = [
        (tag, attribute, key)
        for tag, attribute, key in attribute_entries(scan_index())
        if key and key not in catalog
    ]
    preview = "\n".join(f"<{tag} {attribute}={key!r}>" for tag, attribute, key in missing[:20])
    assert not missing, "missing attribute keys:\n" + preview


def test_every_visible_chinese_attribute_is_marked_for_translation():
    unmarked = unmarked_visible_attributes(scan_index())
    preview = "\n".join(
        f"<{tag} {attribute}={value!r}>" for tag, attribute, value in unmarked[:20]
    )
    assert not unmarked, "Chinese attributes without data-i18n markers:\n" + preview


def test_catalog_is_sorted():
    catalog = load_catalog()
    assert list(catalog) == sorted(catalog)
