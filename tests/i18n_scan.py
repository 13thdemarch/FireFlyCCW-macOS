"""Scan plain JavaScript for Chinese string literals that bypass ``FlyI18n.t``.

The web UI keeps the Chinese source string as the catalogue key, so every
user-visible literal has to reach the DOM through the translation runtime.
This module is intentionally dependency-free: it tokenises just enough
JavaScript (comments, strings, template literals, regular-expression literals
and bracket nesting) to tell whether a literal sits directly inside a
``FlyI18n.t(...)`` call (or an alias bound to it).

Every literal is recorded, including ASCII-only ones: a key such as
``"{label}：{model}"`` contains Chinese punctuation but no Han character, and
it still needs a catalogue entry. Consumers filter with ``Literal.has_cjk``
when they only care about Chinese copy.

A literal is considered kept when ``// i18n: keep`` appears on its own start
line (as a trailing comment) or on its own line immediately above it, so
multi-line templates can be opted out by annotating the first line of the
statement. A trailing comment on the previous line belongs to that line's
statement and does not carry over.

A literal passed to ``t()`` as part of a concatenation (for example
``t("前缀" + value)``) is not a usable catalogue key; it is reported as
untranslated and flagged with ``Literal.concatenated`` so the sweep fails
loudly instead of letting Chinese survive inside a composed string.

An alias is any identifier bound to ``FlyI18n.t`` (``const tr = FlyI18n.t``)
or ``t`` destructured from ``FlyI18n``. Callers can pass extra names through
``aliases`` when a file binds the function some other way.

It is reused by ``tests/test_i18n_catalog_js.py``; keep it small and
self-contained.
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
    r"\b(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*"
    r"(?:window\s*\.\s*)?FlyI18n\s*\.\s*t\b"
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


@dataclass
class Literal:
    """One string or template literal found in a file."""

    path: str
    line: int
    text: str
    kind: str  # "string" | "template"
    translated: bool
    kept: bool = False
    allowlisted: bool = False
    has_substitution: bool = False
    has_cjk: bool = False
    concatenated: bool = False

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
        return [
            item for item in self.literals
            if item.has_cjk and item.kept and not item.translated
        ]

    @property
    def allowlisted(self) -> list[Literal]:
        return [
            item for item in self.literals
            if item.has_cjk and item.allowlisted and not item.translated and not item.kept
        ]

    @property
    def offenders(self) -> list[Literal]:
        return [item for item in self.literals if item.has_cjk and not item.exempt]

    @property
    def concatenated(self) -> list[Literal]:
        return [item for item in self.literals if item.concatenated]

    def summary(self) -> str:
        return (
            f"{self.path}: {len(self.offenders)} untranslated CJK literal(s) "
            f"(translated {len(self.translated)}, kept {len(self.kept)}, "
            f"allowlisted {len(self.allowlisted)}, total {self.total})"
        )


class _Lexer:
    def __init__(
        self,
        source: str,
        path: str,
        allowlist: frozenset[str],
        aliases: Iterable[str] = (),
    ):
        self.source = source
        self.path = path
        self.allowlist = allowlist
        self.length = len(source)
        self.line_starts = [0] + [match.end() for match in re.finditer(r"\n", source)]
        self.stack: list[dict[str, object]] = []
        self.tokens: list[tuple[str, str]] = []
        self.literals: list[Literal] = []
        bound = set(T_BINDING.findall(source))
        if T_DESTRUCTURED.search(source):
            bound.add("t")
        self.alias_names = bound | {str(name) for name in aliases}

    # -- helpers ---------------------------------------------------------
    def line_of(self, position: int) -> int:
        return bisect.bisect_right(self.line_starts, position)

    def line_text(self, position: int) -> str:
        return self.line_text_at(self.line_of(position))

    def line_text_at(self, line: int) -> str:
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
        if not self.tokens or self.tokens[-1][0] != "ident":
            return False
        if len(self.tokens) >= 3 and self.tokens[-2] == ("punct", "."):
            return self.tokens[-3] == ("ident", "FlyI18n")
        return self.tokens[-1][1] in self.alias_names

    def keep_comment_near(self, position: int) -> bool:
        line = self.line_of(position)
        if KEEP.search(self.line_text_at(line)):
            return True
        if line > 1:
            above = self.line_text_at(line - 1)
            # Only a comment-only line annotates the next statement; a trailing
            # comment on the previous statement must not leak forward.
            if above.lstrip().startswith("//") and KEEP.search(above):
                return True
        return False

    def finalize(self, context: dict[str, object]) -> None:
        if not context.get("t") or not context.get("concat"):
            return
        for index in context.get("literals", []):
            literal = self.literals[index]
            literal.translated = False
            literal.concatenated = True

    def pop_to(self, opening: str) -> None:
        while self.stack:
            context = self.stack.pop()
            self.finalize(context)
            if context.get("char") == opening:
                return

    def record(self, position: int, text: str, kind: str, has_substitution: bool = False) -> None:
        index = len(self.literals)
        self.literals.append(Literal(
            path=self.path,
            line=self.line_of(position),
            text=text,
            kind=kind,
            translated=self.translated_here(),
            kept=self.keep_comment_near(position),
            allowlisted=text in self.allowlist,
            has_substitution=has_substitution,
            has_cjk=has_cjk(text),
        ))
        # Only a literal directly in this call's argument frame can be part of
        # its key; a literal nested in a params object is its own value.
        if self.stack:
            self.stack[-1].setdefault("literals", []).append(index)  # type: ignore[union-attr]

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
            if char == "+" and self.stack and self.stack[-1].get("t"):
                # ``t("前缀" + value)`` composes the key at runtime; the literal
                # is not a catalogue key, so the whole call stays untranslated.
                self.stack[-1]["concat"] = True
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
    aliases: Iterable[str] = (),
) -> ScanResult:
    """Scan JavaScript source, recording every literal and its wrapper state.

    ``aliases`` extends the automatically detected names bound to
    ``FlyI18n.t`` (for example ``aliases=("tr",)`` when a file does
    ``const tr = t``).
    """
    return _Lexer(source, path, allowlist, aliases).scan()


def scan_js_file(
    path: str | Path,
    allowlist: frozenset[str] = DEFAULT_ALLOWLIST,
    aliases: Iterable[str] = (),
) -> ScanResult:
    path = Path(path)
    source = path.read_text(encoding="utf-8")
    return scan_js_source(source, str(path), allowlist, aliases)


def scan_js_files(
    paths: Iterable[str | Path],
    allowlist: frozenset[str] = DEFAULT_ALLOWLIST,
    aliases: Iterable[str] = (),
) -> list[ScanResult]:
    return [scan_js_file(path, allowlist, aliases) for path in paths]


def format_report(
    results: Sequence[ScanResult],
    max_examples: int = 10,
) -> str:
    """Render per-file counts plus the first offending literals per file."""
    lines: list[str] = []
    for result in results:
        lines.append(result.summary())
        for literal in result.offenders[:max_examples]:
            note = " [concatenated t() argument]" if literal.concatenated else ""
            lines.append(f"  {literal.path}:{literal.line}: {literal.text!r}{note}")
        hidden = len(result.offenders) - max_examples
        if hidden > 0:
            lines.append(f"  ... and {hidden} more")
    return "\n".join(lines)
