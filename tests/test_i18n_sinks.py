"""Every Python-side user-visible string is translated or explicitly marked.

The scan walks the AST rather than matching lines so a string assigned to a
variable and only later handed to a notice/dialog is still found.  A literal is
allowed when it is an argument of ``tr(...)`` or when an enclosing statement,
function or class carries ``# i18n: not-user-visible``.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "fireflyccw"
CATALOG = PACKAGE / "i18n" / "en-US.json"
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
PRAGMA = "# i18n: not-user-visible"

EXCLUDED_FILES = {
    "character/firefly/voice_core.py",  # Task 9 persona
    "thinking.py",  # Task 9 reasoning labels
}


def scoped_modules() -> list[Path]:
    modules = []
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        if rel.startswith("i18n/") or rel.startswith("conversation/web/"):
            continue
        if rel in EXCLUDED_FILES:
            continue
        modules.append(path)
    return modules


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    mapping: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            mapping[child] = node
    return mapping


def _marked(lines: list[str], node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    def line_has(index: int) -> bool:
        return 0 <= index < len(lines) and PRAGMA in lines[index]

    if line_has(node.lineno - 1):  # trailing pragma on the literal's line
        return True
    cursor: ast.AST | None = node
    while cursor is not None:
        start = getattr(cursor, "lineno", None)
        if start is not None and (line_has(start - 1) or line_has(start - 2)):
            return True  # pragma above the statement / def / class
        cursor = parents.get(cursor)
    return False


def _inside_tr(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    cursor = parents.get(node)
    while cursor is not None:
        if isinstance(cursor, ast.Call) and isinstance(cursor.func, ast.Name) and cursor.func.id == "tr":
            return True
        cursor = parents.get(cursor)
    return False


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if ast.get_docstring(node, clean=False) is not None and node.body:
                ids.add(id(node.body[0].value))
    return ids


def scan() -> list[str]:
    offenders: list[str] = []
    for path in scoped_modules():
        source = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        parents = _parents(tree)
        docstrings = _docstring_ids(tree)
        lines = source.splitlines()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in docstrings or not CJK.search(node.value):
                continue
            if _inside_tr(node, parents) or _marked(lines, node, parents):
                continue
            snippet = node.value.replace("\n", "\\n")[:60]
            offenders.append(f"{path.relative_to(ROOT).as_posix()}:{node.lineno}: {snippet!r}")
    return offenders


def test_every_cjk_literal_is_wrapped_or_marked():
    offenders = scan()
    assert not offenders, (
        f"{len(offenders)} CJK string literal(s) are neither wrapped in tr() nor "
        "marked '# i18n: not-user-visible':\n" + "\n".join(offenders)
    )


def _tr_keys() -> set[str]:
    keys: set[str] = set()
    for path in scoped_modules():
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not (isinstance(node.func, ast.Name) and node.func.id == "tr"):
                continue
            if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                keys.add(node.args[0].value)
    return keys


def test_every_translated_key_has_an_english_entry():
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    missing = sorted(key for key in _tr_keys() if CJK.search(key) and key not in catalog)
    assert not missing, f"{len(missing)} tr() key(s) missing from en-US.json:\n" + "\n".join(missing)


def test_catalog_values_keep_placeholders():
    catalog = json.loads(CATALOG.read_text(encoding="utf-8"))
    placeholders = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")
    broken = []
    for key, value in catalog.items():
        if not CJK.search(key):
            continue
        wanted = set(placeholders.findall(key))
        got = set(placeholders.findall(value))
        if wanted != got:
            broken.append(f"{key!r} -> {value!r}: {sorted(wanted)} != {sorted(got)}")
    assert not broken, "catalog placeholders changed:\n" + "\n".join(broken)
