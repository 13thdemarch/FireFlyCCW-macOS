"""Scan plain JavaScript for Chinese string literals that bypass ``FlyI18n.t``.

The web UI keeps the Chinese source string as the catalogue key, so every
user-visible literal has to reach the DOM through the translation runtime.
This module is intentionally dependency-free: it tokenises just enough
JavaScript (comments, strings, template literals, regular-expression literals
and bracket nesting) to tell whether a literal sits directly inside a
``FlyI18n.t(...)`` call (or an alias bound to it).

It is reused by ``tests/test_i18n_catalog_js.py`` and by
``scripts/check_i18n.py``; keep it small and self-contained.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
KEEP = re.compile(r"//\s*i18n:\s*keep\b")
T_BINDING = re.compile(
    r"\b(?:const|let|var)\s+t\s*=\s*(?:window\s*\.\s*)?FlyI18n\s*\.\s*t\b"
)
T_DESTRUCTURED = re.compile(
    r"\b(?:const|let|var)\s*\{\s*t(?:\s*,[^}]*)?\}\s*=\s*(?:window\s*\.\s*)?FlyI18n\b"
)
IDENT_START = re.compile(r"[A-Za-z_$]")
IDENT = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
NUMBER = re.compile(r"[0-9][0-9A-Fa-f_xXoObBeE.+-]*")

# Literals that are product identifiers rather than UI copy: model ids, tool
# names, provider slugs. A catalogue must never translate these, and the
# scanner must not demand a ``t()`` wrapper for them. Callers extend this set
# for their own files.
DEFAULT_ALLOWLIST: frozenset[str] = frozenset()

REGEX_PREFIX_KEYWORDS = frozenset({
    "return", "typeof", "case", "delete", "void", "instanceof", "in", "of",
    "new", "yield", "await", "else", "do", "throw",
})


def has_cjk(text: str) -> bool:
    return bool(text and CJK.search(text))


@dataclass(frozen=True)
class Literal:
    """One CJK-bearing string or template literal found in a file."""

    path: str
    line: int
    text: str
    kind: str  # "string" | "template"
    translated: bool
    kept: bool = False
    allowlisted: bool = False
    has_substitution: bool = False

    @property
    def exempt(self) -> bool:
        return self.translated or self.kept or self.allowlisted


@dataclass
class ScanResult:
    path: str
    literals: list[Literal] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.literals)

    @property
    def translated(self) -> list[Literal]:
        return [item for item in self.literals if item.translated]

    @property
    def kept(self) -> list[Literal]:
        return [item for item in self.literals if item.kept and not item.translated]

    @property
    def allowlisted(self) -> list[Literal]:
        return [
            item for item in self.literals
            if item.allowlisted and not item.translated and not item.kept
        ]

    @property
    def offenders(self) -> list[Literal]:
        return [item for item in self.literals if not item.exempt]

    def summary(self) -> str:
        return (
            f"{self.path}: {len(self.offenders)} untranslated CJK literal(s) "
            f"(translated {len(self.translated)}, kept {len(self.kept)}, "
            f"allowlisted {len(self.allowlisted)}, total {self.total})"
        )


class _Lexer:
    def __init__(self, source: str, path: str, allowlist: frozenset[str]):
        self.source = source
        self.path = path
        self.allowlist = allowlist
        self.length = len(source)
        self.line_starts = [0] + [match.end() for match in re.finditer(r"\n", source)]
        self.stack: list[dict[str, object]] = []
        self.tokens: list[tuple[str, str]] = []
        self.literals: list[Literal] = []
        self.t_bound = bool(T_BINDING.search(source) or T_DESTRUCTURED.search(source))

    # -- helpers ---------------------------------------------------------
    def line_of(self, position: int) -> int:
        return bisect.bisect_right(self.line_starts, position)

    def line_text(self, position: int) -> str:
        line = self.line_of(position)
        start = self.line_starts[line - 1]
        end = self.source.find("\n", start)
        return self.source[start:] if end < 0 else self.source[start:end]

    def push(self, kind: str, value: str) -> None:
        self.tokens.append((kind, value))
        if len(self.tokens) > 8:
            del self.tokens[:-8]

    def translated_here(self) -> bool:
        return bool(self.stack) and bool(self.stack[-1].get("t"))

    def is_t_call(self) -> bool:
        if not self.tokens or self.tokens[-1] != ("ident", "t"):
            return False
        if len(self.tokens) >= 3 and self.tokens[-2] == ("punct", "."):
            return self.tokens[-3] == ("ident", "FlyI18n")
        return self.t_bound

    def pop_to(self, opening: str) -> None:
        while self.stack:
            context = self.stack.pop()
            if context.get("char") == opening:
                return

    def record(self, position: int, text: str, kind: str, has_substitution: bool = False) -> None:
        if not has_cjk(text):
            return
        translated = self.translated_here()
        kept = bool(KEEP.search(self.line_text(position)))
        allowlisted = text in self.allowlist
        self.literals.append(Literal(
            path=self.path,
            line=self.line_of(position),
            text=text,
            kind=kind,
            translated=translated,
            kept=kept,
            allowlisted=allowlisted,
            has_substitution=has_substitution,
        ))

    # -- lexical scanning ------------------------------------------------
    def scan(self) -> ScanResult:
        self.scan_code(0, None, 0)
        return ScanResult(self.path, self.literals)

    def scan_code(self, pos: int, stop: str | None, base_depth: int) -> int:
        while pos < self.length:
            char = self.source[pos]
            if stop is not None and char == stop and len(self.stack) == base_depth:
                return pos + 1
            if char in " \t\r\n\f\v":
                pos += 1
                continue
            if char == "/" and self.source.startswith("//", pos):
                newline = self.source.find("\n", pos)
                pos = self.length if newline < 0 else newline + 1
                continue
            if char == "/" and self.source.startswith("/*", pos):
                end = self.source.find("*/", pos + 2)
                pos = self.length if end < 0 else end + 2
                continue
            if char in "'\"":
                pos = self.scan_string(pos, char)
                continue
            if char == "`":
                pos = self.scan_template(pos)
                continue
            if char == "/" and self.can_start_regex():
                pos = self.scan_regex(pos)
                continue
            if char in "([{":
                if char == "(":
                    self.stack.append({"char": char, "t": self.is_t_call()})
                else:
                    self.stack.append({"char": char, "t": False})
                self.push("punct", char)
                pos += 1
                continue
            if char in ")]}":
                self.pop_to({")": "(", "]": "[", "}": "{"}[char])
                self.push("punct", char)
                pos += 1
                continue
            if char in ".,;:?+-*%&|^!~=<>":
                self.push("punct", char)
                pos += 1
                continue
            match = IDENT.match(self.source, pos)
            if match:
                self.push("ident", match.group(0))
                pos = match.end()
                continue
            match = NUMBER.match(self.source, pos)
            if match:
                self.push("number", match.group(0))
                pos = match.end()
                continue
            self.push("punct", char)
            pos += 1
        return pos

    def scan_string(self, pos: int, quote: str) -> int:
        start = pos
        pos += 1
        chunks: list[str] = []
        while pos < self.length:
            char = self.source[pos]
            if char == "\\" and pos + 1 < self.length:
                chunks.append(self.source[pos:pos + 2])
                pos += 2
                continue
            if char == quote:
                pos += 1
                break
            if char == "\n":
                break
            chunks.append(char)
            pos += 1
        self.push("string", "".join(chunks))
        self.record(start, "".join(chunks), "string")
        return pos

    def scan_template(self, pos: int) -> int:
        start = pos
        pos += 1
        chunks: list[str] = []
        has_substitution = False
        while pos < self.length:
            char = self.source[pos]
            if char == "\\" and pos + 1 < self.length:
                chunks.append(self.source[pos:pos + 2])
                pos += 2
                continue
            if char == "`":
                pos += 1
                break
            if char == "$" and self.source.startswith("${", pos):
                has_substitution = True
                pos += 2
                self.stack.append({"char": "{", "t": False})
                pos = self.scan_code(pos, "}", len(self.stack))
                self.pop_to("{")
                continue
            chunks.append(char)
            pos += 1
        text = "".join(chunks)
        self.push("template", text)
        self.record(start, text, "template", has_substitution=has_substitution)
        return pos

    def can_start_regex(self) -> bool:
        if not self.tokens:
            return True
        kind, value = self.tokens[-1]
        if kind == "ident":
            return value in REGEX_PREFIX_KEYWORDS
        if kind in {"number", "string", "template"}:
            return False
        return value not in {")", "]", "}"}

    def scan_regex(self, pos: int) -> int:
        pos += 1
        in_class = False
        while pos < self.length:
            char = self.source[pos]
            if char == "\\":
                pos += 2
                continue
            if char == "[":
                in_class = True
            elif char == "]":
                in_class = False
            elif char == "/" and not in_class:
                pos += 1
                while pos < self.length and self.source[pos].isalpha():
                    pos += 1
                return pos
            elif char == "\n":
                return pos
            pos += 1
        return pos


def scan_js_source(
    source: str,
    path: str = "<memory>",
    allowlist: frozenset[str] = DEFAULT_ALLOWLIST,
) -> ScanResult:
    """Scan JavaScript source text for untranslated CJK literals."""
    return _Lexer(source, path, allowlist).scan()


def scan_js_file(
    path: str | Path,
    allowlist: frozenset[str] = DEFAULT_ALLOWLIST,
) -> ScanResult:
    path = Path(path)
    source = path.read_text(encoding="utf-8")
    return scan_js_source(source, str(path), allowlist)


def scan_js_files(
    paths: Iterable[str | Path],
    allowlist: frozenset[str] = DEFAULT_ALLOWLIST,
) -> list[ScanResult]:
    return [scan_js_file(path, allowlist) for path in paths]


def format_report(
    results: Sequence[ScanResult],
    max_examples: int = 10,
) -> str:
    """Render per-file counts plus the first offending literals per file."""
    lines: list[str] = []
    for result in results:
        lines.append(result.summary())
        for literal in result.offenders[:max_examples]:
            lines.append(f"  {literal.path}:{literal.line}: {literal.text!r}")
        hidden = len(result.offenders) - max_examples
        if hidden > 0:
            lines.append(f"  ... and {hidden} more")
    return "\n".join(lines)
