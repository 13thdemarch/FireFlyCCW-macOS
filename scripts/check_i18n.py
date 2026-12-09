#!/usr/bin/env python3
"""Verify the translation catalogue and that user-visible strings reach ``tr()``.

The model is string-as-key: the Chinese source text is the catalogue key and
``en-US.json`` maps it to English. This checker is the build gate for that
contract. It has no third-party imports and runs as::

    python scripts/check_i18n.py [--root PATH] [--json]

Checks
------
Catalogue (``src/fireflyccw/i18n/en-US.json``):
  * parses as a flat JSON object of ``str -> str``;
  * keys are in Python-sorted order and contain no duplicates;
  * no value contains CJK text (a value of ``""`` means intentionally
    identical in both languages);
  * every value has exactly the same placeholders, including unnamed ``{}`` /
    ``{0}``, as its key.

Coverage:
  * every literal first argument of a ``tr(...)`` / ``i18n.tr(...)`` call in
    ``src/fireflyccw/**/*.py`` must have a catalogue entry (``missing``);
  * every catalogue key must still appear somewhere in the source. A key is
    used when it is any Python string constant (tool-label tables reference
    keys without calling ``tr`` directly yet) or appears in a web ``.js`` /
    ``.html`` file, whose static markup and ``FlyI18n.t`` calls share this
    catalogue (``orphans``).

Sinks:
  * string literals passed directly to user-visible Qt APIs without ``tr()``
    are reported: ``QMessageBox`` static helpers, ``setText``,
    ``setWindowTitle``, ``setTitle``, ``setPlaceholderText``, ``setToolTip``,
    ``addItem``, ``setTabText`` and the positional text or ``text=`` keyword of
    ``QAction`` / ``addAction``.
  * a direct string-literal argument of a raised exception (``raise
    SomeError("中文提示")``) is reported when it contains CJK text: exception
    messages reach dialogs, bridge replies and the CLI, so they must go
    through ``tr()`` like any other user-visible string.
  * A literal is exempt only when it is wrapped in ``tr()``; when a
    ``# i18n: not-user-visible`` pragma covers the literal's own statement
    (or assignment) line, that line's comment line above, or the nearest
    enclosing ``def`` / ``class`` line; when it is structural (empty,
    digits/punctuation only, a pure ``%s`` / ``{}`` / ``{0}`` / ``{name}``
    format placeholder, or a keyboard shortcut such as ``Ctrl+N`` / ``F5``);
    or when it lives under ``src/fireflyccw/i18n/``. English UI prose is never
    exempt by being ASCII.

Exit status is 1 when anything is reported. On success the checker prints
``i18n ok: <n> keys, <m> tr() sites, <k> sinks``.
"""

from __future__ import annotations

import argparse
import ast
import html
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

CATALOG_REL = Path("src/fireflyccw/i18n/en-US.json")
PACKAGE_REL = Path("src/fireflyccw")
I18N_PREFIX = "src/fireflyccw/i18n/"
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
# ``{name}``, ``{0}`` and ``{}`` (Python ``str.format``); ``{0}`` is treated as
# the same unnamed placeholder as ``{}`` for parity purposes.
PLACEHOLDER_RE = re.compile(r"\{\d*\}|\{([A-Za-z_][A-Za-z0-9_]*)\}")
# Structural strings that cannot need translating at a sink: format
# placeholders (``%s``, ``%1$s``, ``{}``, ``{0}``, ``{name}``), keyboard
# shortcuts (``Ctrl+N``, ``⌘Q``, ``F5``). Anything containing prose words is
# deliberately not covered, even when ASCII.
_FORMAT_PLACEHOLDER = (
    r"(?:%(?:\d+\$)?[-#0 +]*\d*(?:\.\d+)?[diouxXeEfFgGcrsa%]"
    r"|\{\d*\}"
    r"|\{[A-Za-z_][A-Za-z0-9_]*\})"
)
FORMAT_ONLY_RE = re.compile(
    rf"^{_FORMAT_PLACEHOLDER}(?:[\s,/:|.+\-]*{_FORMAT_PLACEHOLDER})*$"
)
SHORTCUT_RE = re.compile(
    r"^(?:(?:Ctrl|Alt|Shift|Cmd|Command|Meta|Super|Win|⌘|⌥|⇧|⌃)"
    r"(?:\+(?:Ctrl|Alt|Shift|Cmd|Meta|⇧|⌥|⌃|[A-Za-z0-9]|F(?:[1-9]|1[0-2])))*"
    r"|F(?:[1-9]|1[0-2]))$"
)
PRAGMA = "# i18n: not-user-visible"

SINK_METHODS = frozenset({
    "setText",
    "setWindowTitle",
    "setTitle",
    "setPlaceholderText",
    "setToolTip",
    "addItem",
    "setTabText",
})
MESSAGE_BOX_METHODS = frozenset({
    "information",
    "warning",
    "critical",
    "question",
    "about",
    "aboutQt",
})


@dataclass
class MissingKey:
    key: str
    sites: list[str] = field(default_factory=list)


@dataclass
class Sink:
    file: str
    line: int
    text: str


@dataclass
class Report:
    root: Path
    keys: int = 0
    tr_sites: int = 0
    catalogue: list[str] = field(default_factory=list)
    missing: list[MissingKey] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    sinks: list[Sink] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.catalogue or self.missing or self.orphans or self.sinks)

    def as_dict(self) -> dict[str, object]:
        return {
            "ok": self.ok,
            "keys": self.keys,
            "tr_sites": self.tr_sites,
            "catalogue": list(self.catalogue),
            "missing": [
                {"key": item.key, "sites": list(item.sites)}
                for item in self.missing
            ],
            "orphans": list(self.orphans),
            "sinks": [
                {"file": item.file, "line": item.line, "text": item.text}
                for item in self.sinks
            ],
        }

    def findings(self) -> list[str]:
        lines: list[str] = []
        lines.extend(self.catalogue)
        for item in self.missing:
            where = ", ".join(item.sites[:3])
            if len(item.sites) > 3:
                where += f", +{len(item.sites) - 3} more"
            lines.append(f"missing en-US entry for {item.key!r} (used at {where})")
        for key in self.orphans:
            lines.append(f"orphan catalogue key (never used in source): {key!r}")
        for sink in self.sinks:
            lines.append(
                f"{sink.file}:{sink.line}: untranslated UI string: {sink.text!r}"
            )
        return lines


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    mapping: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            mapping[child] = node
    return mapping


def _inside_tr(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    cursor = parents.get(node)
    while cursor is not None:
        if isinstance(cursor, ast.Call) and _is_tr_call(cursor):
            return True
        cursor = parents.get(cursor)
    return False


def _is_structural(text: str) -> bool:
    """True for strings that are not UI prose at all.

    Exempt: empty/whitespace-only strings, strings without an ASCII letter
    (digits and punctuation), pure format placeholders, and keyboard
    shortcuts. English UI copy such as ``"Clear cache"`` is intentionally
    *not* exempt — it must be translated and would otherwise pass silently.
    """
    if not text.strip():
        return True
    if CJK_RE.search(text):
        return False
    if not any(character.isalpha() for character in text):
        return True
    return bool(FORMAT_ONLY_RE.fullmatch(text) or SHORTCUT_RE.fullmatch(text))


def _placeholders(text: str) -> dict[str, int]:
    """Count ``{name}`` / ``{0}`` / ``{}`` placeholders, unnamed merged."""
    counts: dict[str, int] = {}
    for match in PLACEHOLDER_RE.finditer(text):
        name = match.group(1)
        token = f"{{{name}}}" if name else "{}"
        counts[token] = counts.get(token, 0) + 1
    return counts


def _has_pragma(
    node: ast.AST,
    parents: dict[ast.AST, ast.AST],
    lines: list[str],
) -> bool:
    """True when the pragma covers ``node``.

    The scope is deliberately narrow: the literal's own statement line (which
    is also its assignment line), that line's comment line directly above, and
    the nearest enclosing ``def`` / ``class`` line (plus its comment line).
    Intermediate ``if`` / ``for`` / ``with`` lines do not exempt the body.
    """

    def marked(lineno: int) -> bool:
        if 0 < lineno <= len(lines) and PRAGMA in lines[lineno - 1]:
            return True
        # A pragma above the statement only counts when that line is a
        # comment-only line, so a trailing pragma on an unrelated previous
        # statement cannot leak forward.
        above = lineno - 1
        if 0 < above <= len(lines):
            line = lines[above - 1].strip()
            if line.startswith("#") and PRAGMA in line:
                return True
        return False

    statement: ast.AST | None = node
    while statement is not None and not isinstance(statement, ast.stmt):
        statement = parents.get(statement)
    scope: list[ast.AST] = []
    if statement is not None:
        scope.append(statement)
    cursor = statement if statement is not None else node
    while cursor is not None:
        cursor = parents.get(cursor)
        if isinstance(cursor, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope.append(cursor)
            break
    return any(
        marked(lineno)
        for lineno in (getattr(item, "lineno", None) for item in scope)
        if lineno is not None
    )


def _is_tr_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id == "tr"
    if isinstance(func, ast.Attribute):
        return func.attr == "tr"
    return False


def _terminal_name(func: ast.expr) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _literal_args(node: ast.Call) -> list[ast.Constant]:
    """Direct string-literal arguments; f-string fragments do not count."""

    def direct(value: ast.expr) -> ast.Constant | None:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return value
        return None

    found = [item for item in (direct(arg) for arg in node.args) if item]
    found.extend(
        item
        for item in (
            direct(keyword.value) for keyword in node.keywords
        )
        if item
    )
    return found


def _sink_literals(node: ast.Call) -> list[ast.Constant]:
    """Return the string literals that reach a user-visible API in ``node``."""
    name = _terminal_name(node.func)
    if name is None:
        return []
    if name in MESSAGE_BOX_METHODS:
        # ``QMessageBox.information(parent, title, text)``; the parent is not
        # a string, so every literal argument is copy.
        func = node.func
        if not isinstance(func, ast.Attribute):
            return []
        owner = func.value
        if isinstance(owner, ast.Name) and owner.id == "QMessageBox":
            return _literal_args(node)
        if isinstance(owner, ast.Attribute) and owner.attr == "QMessageBox":
            return _literal_args(node)
        return []
    if name in SINK_METHODS:
        return _literal_args(node)
    if name == "QAction":
        literals = _literal_args(node)
        # ``QAction("text", parent)``: the first positional literal is copy.
        if node.args:
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                if first not in literals:
                    literals.insert(0, first)
        return literals
    if name == "addAction":
        # ``addAction(text)`` and ``addAction(icon, text)`` both pass the copy
        # positionally; ``text=`` covers the keyword form.
        return _literal_args(node)
    return []


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _check_catalogue(root: Path, report: Report) -> dict[str, str] | None:
    path = root / CATALOG_REL
    relative = CATALOG_REL.as_posix()
    if not path.is_file():
        report.catalogue.append(f"{relative}: missing catalogue file")
        return None
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        report.catalogue.append(f"{relative}: cannot read: {exc}")
        return None

    duplicates: list[str] = []

    def collect(pairs: list[tuple[str, object]]) -> dict[str, object]:
        seen: dict[str, object] = {}
        for key, value in pairs:
            if key in seen and key not in duplicates:
                duplicates.append(key)
            seen[key] = value
        return seen

    try:
        data = json.loads(text, object_pairs_hook=collect)
    except ValueError as exc:
        report.catalogue.append(f"{relative}: invalid JSON: {exc}")
        return None

    if not isinstance(data, dict):
        report.catalogue.append(f"{relative}: catalogue must be a JSON object")
        return None

    for key in duplicates:
        report.catalogue.append(f"{relative}: duplicate key: {key!r}")

    keys = list(data)
    if keys != sorted(keys):
        first = next(
            (keys[index] for index in range(1, len(keys)) if keys[index - 1] > keys[index]),
            keys[0] if keys else None,
        )
        report.catalogue.append(
            f"{relative}: keys are not sorted (first out of order: {first!r})"
        )

    catalogue: dict[str, str] = {}
    for key, value in data.items():
        if not isinstance(value, str):
            report.catalogue.append(
                f"{relative}: value for {key!r} is not a string: {value!r}"
            )
            continue
        if CJK_RE.search(value):
            report.catalogue.append(
                f"{relative}: CJK value for {key!r}: {value!r}"
            )
        expected = _placeholders(key)
        actual = _placeholders(value)
        if expected != actual:
            report.catalogue.append(
                f"{relative}: placeholder mismatch for {key!r}: "
                f"{dict(sorted(expected.items()))} != "
                f"{dict(sorted(actual.items()))}"
            )
        catalogue[key] = value

    report.keys = len(catalogue)
    return catalogue


def _python_files(root: Path) -> list[Path]:
    package = root / PACKAGE_REL
    if not package.is_dir():
        return []
    return sorted(package.rglob("*.py"))


def _scan_python(
    root: Path,
    catalogue: dict[str, str],
    report: Report,
) -> tuple[dict[str, list[str]], set[str]]:
    """Collect tr() keys with sites and every Python string constant."""
    used_literals: dict[str, list[str]] = {}
    constants: set[str] = set()
    for path in _python_files(root):
        relative = _relative(path, root)
        if relative.startswith(I18N_PREFIX):
            # The catalogue and loader contain translation data and the key
            # list itself; their literals are not user-facing UI sites.
            continue
        try:
            source = path.read_text(encoding="utf-8-sig")
            tree = ast.parse(source, filename=relative)
        except (OSError, SyntaxError, UnicodeDecodeError) as exc:
            report.catalogue.append(f"{relative}: cannot parse: {exc}")
            continue
        parents = _parents(tree)
        lines = source.splitlines()
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                constants.add(node.value)
            if not isinstance(node, ast.Call) or not _is_tr_call(node):
                continue
            report.tr_sites += 1
            if not node.args:
                continue
            first = node.args[0]
            if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
                continue
            key = first.value
            used_literals.setdefault(key, []).append(f"{relative}:{node.lineno}")

        # Sink scan is separate so the pragma map is built once per module.
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for literal in _sink_literals(node):
                if _inside_tr(literal, parents):
                    continue
                if _has_pragma(literal, parents, lines):
                    continue
                value = literal.value
                if _is_structural(value):
                    continue
                report.sinks.append(
                    Sink(
                        file=relative,
                        line=literal.lineno,
                        text=value.replace("\n", "\\n")[:80],
                    )
                )

        # Raised exception messages are user-visible too: they surface in
        # dialogs, bridge replies and CLI output. Only direct literal
        # arguments count, so dynamic text built with f-strings or helper
        # calls is not mistaken for a literal sink.
        for node in ast.walk(tree):
            if not isinstance(node, ast.Raise) or not isinstance(node.exc, ast.Call):
                continue
            for literal in _literal_args(node.exc):
                if _inside_tr(literal, parents):
                    continue
                if _has_pragma(literal, parents, lines):
                    continue
                value = literal.value
                if not CJK_RE.search(value):
                    continue
                report.sinks.append(
                    Sink(
                        file=relative,
                        line=literal.lineno,
                        text=value.replace("\n", "\\n")[:80],
                    )
                )
    return used_literals, constants


def _web_text(root: Path) -> str:
    package = root / PACKAGE_REL
    if not package.is_dir():
        return ""
    chunks: list[str] = []
    for pattern in ("*.js", "*.html"):
        for path in package.rglob(pattern):
            try:
                chunks.append(html.unescape(path.read_text(encoding="utf-8-sig")))
            except (OSError, UnicodeDecodeError):
                continue
    return "\n".join(chunks)


def check(root: Path) -> Report:
    report = Report(root=root)
    catalogue = _check_catalogue(root, report)
    if catalogue is None:
        return report

    used_literals, constants = _scan_python(root, catalogue, report)
    for key in sorted(used_literals):
        if key not in catalogue:
            report.missing.append(MissingKey(key, used_literals[key]))
    report.missing.sort(key=lambda item: item.key)

    web = _web_text(root)
    for key in catalogue:
        if key in constants or key in web:
            continue
        report.orphans.append(key)
    report.orphans.sort()

    report.sinks.sort(key=lambda item: (item.file, item.line, item.text))
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="repository root (defaults to the checkout containing this script)",
    )
    parser.add_argument("--json", action="store_true", help="print a JSON report")
    args = parser.parse_args(argv)

    report = check(args.root.resolve())
    if args.json:
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
    elif report.ok:
        print(
            f"i18n ok: {report.keys} keys, {report.tr_sites} tr() sites, "
            f"{len(report.sinks)} sinks"
        )
    else:
        for line in report.findings():
            print(line, file=sys.stderr)
        print(
            f"i18n check failed: {len(report.catalogue)} catalogue issue(s), "
            f"{len(report.missing)} missing, {len(report.orphans)} orphan(s), "
            f"{len(report.sinks)} sink(s)",
            file=sys.stderr,
        )
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
