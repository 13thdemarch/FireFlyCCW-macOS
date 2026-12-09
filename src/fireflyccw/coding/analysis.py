"""Code intelligence and safe repository file operations."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from .tools import (
    SEARCH_MAX_FILE_BYTES,
    IgnoreRules,
    _run,
    _walk,
    is_binary,
    is_link,
    read_text_file,
    resolve_path,
)
from ..i18n import tr


_PYTHON_EXTENSIONS = {".py"}
_JS_EXTENSIONS = {".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"}
_GO_EXTENSIONS = {".go"}
_RUST_EXTENSIONS = {".rs"}
_JAVA_EXTENSIONS = {".java"}
_CPP_EXTENSIONS = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx"}
_CSS_EXTENSIONS = {".css", ".scss", ".less"}
_HTML_EXTENSIONS = {".html", ".htm"}
_MARKDOWN_EXTENSIONS = {".md", ".markdown"}
_DIAGNOSTIC_EXTENSIONS = {".py", ".json", ".toml", ".xml", ".svg"}


def _symbol(line: int, kind: str, name: str, signature: str | None = None,
            end: int | None = None, indent: int = 0) -> dict:
    return {
        "line": line,
        "end": end or line,
        "kind": kind,
        "name": name,
        "signature": signature or name,
        "indent": indent,
    }


def _line_signature(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).strip(" :{")


def _python_arg_text(arguments: ast.arguments) -> str:
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults = [None] * (len(positional) - len(arguments.defaults)) + list(arguments.defaults)
    parts = []
    for argument, default in zip(positional, defaults):
        item = ast.unparse(argument)
        if default is not None:
            item += "=" + ast.unparse(default)
        parts.append(item)
    if arguments.vararg:
        parts.append("*" + ast.unparse(arguments.vararg))
    elif arguments.kwonlyargs:
        parts.append("*")
    for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
        item = ast.unparse(argument)
        if default is not None:
            item += "=" + ast.unparse(default)
        parts.append(item)
    if arguments.kwarg:
        parts.append("**" + ast.unparse(arguments.kwarg))
    return ", ".join(parts)


def _python_function_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    signature = f"{prefix} {node.name}({_python_arg_text(node.args)})"
    if node.returns:
        signature += " -> " + ast.unparse(node.returns)
    return signature


def _python_outline(text: str) -> list[dict]:
    tree = ast.parse(text)
    symbols = []

    def nested_statements(node: ast.AST) -> list[ast.stmt]:
        result = []
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                result.append(child)
            else:
                result.extend(nested_statements(child))
        return result

    def visit(body: list[ast.stmt], indent: int, in_class: bool = False) -> None:
        for node in body:
            if isinstance(node, ast.ClassDef):
                symbols.append(_symbol(node.lineno, "class", node.name, f"class {node.name}",
                                       getattr(node, "end_lineno", node.lineno), indent))
                visit(node.body, indent + 1, True)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                kind = "method" if in_class else "function"
                symbols.append(_symbol(
                    node.lineno, kind, node.name, _python_function_signature(node),
                    getattr(node, "end_lineno", node.lineno), indent,
                ))
                visit(node.body, indent + 1, in_class)
            elif indent == 0 and isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = [
                    target.id for target in targets
                    if isinstance(target, ast.Name) and target.id.isupper()
                ]
                for name in names:
                    symbols.append(_symbol(node.lineno, "constant", name, name,
                                           getattr(node, "end_lineno", node.lineno), indent))
            elif isinstance(node, ast.stmt):
                visit(nested_statements(node), indent, in_class)

    visit(tree.body, 0)
    return symbols


def _python_regex_outline(text: str) -> list[dict]:
    symbols = []
    lines = text.splitlines()
    class_indents: list[int] = []
    for number, line in enumerate(lines, 1):
        indent = len(line) - len(line.lstrip())
        while class_indents and indent <= class_indents[-1]:
            class_indents.pop()
        match = re.match(r"\s*(async\s+def|def)\s+([A-Za-z_]\w*)\s*(\([^)]*\))?", line)
        if match:
            kind = "method" if class_indents else "function"
            symbols.append(_symbol(
                number, kind, match.group(2),
                f"{match.group(1)} {match.group(2)}{match.group(3) or '()'}",
                number, indent // 4,
            ))
            continue
        match = re.match(r"\s*class\s+([A-Za-z_]\w*)", line)
        if match:
            symbols.append(_symbol(
                number, "class", match.group(1), f"class {match.group(1)}", indent=indent // 4,
            ))
            class_indents.append(indent)
            continue
        match = re.match(r"\s*([A-Z][A-Z0-9_]{2,})\s*(?::[^=]+)?=", line)
        if match and indent == 0:
            symbols.append(_symbol(number, "constant", match.group(1), match.group(1)))
    return symbols


def _regex_outline(ext: str, text: str) -> list[dict]:
    if ext in _PYTHON_EXTENSIONS:
        try:
            return _python_outline(text)
        except SyntaxError:
            return _python_regex_outline(text)

    symbols = []
    lines = text.splitlines()

    def add(number: int, kind: str, name: str, signature: str | None = None) -> None:
        symbols.append(_symbol(number, kind, name, signature or name))

    if ext in _JS_EXTENSIONS:
        patterns = [
            (r"\bclass\s+([A-Za-z_$][\w$]*)", "class"),
            (r"\b(?:export\s+default\s+|export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)",
             "function"),
            (r"\b(?:export\s+)?(?:interface)\s+([A-Za-z_$][\w$]*)", "interface"),
            (r"\b(?:export\s+)?(?:type)\s+([A-Za-z_$][\w$]*)", "type"),
            (r"\b(?:export\s+)?(?:enum)\s+([A-Za-z_$][\w$]*)", "enum"),
            (r"\b(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
             r"(?:async\s*)?(?:function\b|(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>)", "function"),
        ]
        for number, line in enumerate(lines, 1):
            for pattern, kind in patterns:
                match = re.search(pattern, line)
                if match:
                    add(number, kind, match.group(1), _line_signature(line))
                    break
            else:
                method = re.match(
                    r"\s*(?:static\s+|async\s+|get\s+|set\s+)?"
                    r"([A-Za-z_$][\w$]*)\s*\([^;{}]*\)\s*\{", line,
                )
                if method and method.group(1) not in {"if", "for", "while", "switch", "catch", "return"}:
                    add(number, "method", method.group(1), _line_signature(line))
        # A class method can share a line with a class declaration; collect it
        # only when it was not already consumed by the declaration patterns.
        return symbols

    if ext in _GO_EXTENSIONS:
        patterns = [
            (r"\bfunc\s*(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(", "method"),
            (r"\btype\s+([A-Za-z_]\w*)\s+struct\b", "struct"),
            (r"\btype\s+([A-Za-z_]\w*)\s+interface\b", "interface"),
            (r"\btype\s+([A-Za-z_]\w*)\b", "type"),
            (r"^\s*const\s+(?:\(?\s*)?([A-Za-z_]\w*)", "constant"),
            (r"^\s*var\s+([A-Za-z_]\w*)", "variable"),
        ]
        for number, line in enumerate(lines, 1):
            for pattern, kind in patterns:
                match = re.search(pattern, line)
                if match:
                    add(number, kind, match.group(1), _line_signature(line))
                    break
        return symbols

    if ext in _RUST_EXTENSIONS:
        patterns = [
            (r"\b(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)", "function"),
            (r"\b(?:pub\s+)?struct\s+([A-Za-z_]\w*)", "struct"),
            (r"\b(?:pub\s+)?enum\s+([A-Za-z_]\w*)", "enum"),
            (r"\b(?:pub\s+)?trait\s+([A-Za-z_]\w*)", "trait"),
            (r"\bimpl(?:<[^>]+>)?\s+(?:[^{]+?\s+for\s+)?([A-Za-z_]\w*)", "impl"),
            (r"\b(?:pub\s+)?mod\s+([A-Za-z_]\w*)", "module"),
            (r"\b(?:pub\s+)?type\s+([A-Za-z_]\w*)", "type"),
            (r"\b(?:pub\s+)?(?:const|static)\s+([A-Za-z_]\w*)", "constant"),
        ]
        for number, line in enumerate(lines, 1):
            for pattern, kind in patterns:
                match = re.search(pattern, line)
                if match:
                    add(number, kind, match.group(1), _line_signature(line))
                    break
        return symbols

    if ext in _JAVA_EXTENSIONS:
        patterns = [
            (r"\b(class|interface|enum|record)\s+([A-Za-z_]\w*)", None),
            (r"^\s*(?:(?:public|private|protected|static|final|synchronized|abstract)\s+)*"
             r"[\w<>\[\], ?]+\s+([A-Za-z_]\w*)\s*\([^;{}]*\)\s*(?:throws [^{]+)?\{", "method"),
        ]
        for number, line in enumerate(lines, 1):
            match = re.search(patterns[0][0], line)
            if match:
                add(number, match.group(1), match.group(2), _line_signature(line))
                continue
            match = re.search(patterns[1][0], line)
            if match and match.group(1) not in {"if", "for", "while", "switch", "catch"}:
                add(number, "method", match.group(1), _line_signature(line))
        return symbols

    if ext in _CPP_EXTENSIONS:
        patterns = [
            (r"\bnamespace\s+([A-Za-z_]\w*)", "namespace"),
            (r"\b(?:class|struct|enum)\s+([A-Za-z_]\w*)", None),
            (r"\btypedef\b[^;]*\b([A-Za-z_]\w*)\s*;", "typedef"),
            (r"^\s*(?:(?:static|inline|virtual|constexpr|const|unsigned|signed|long|short)\s+)*"
             r"[\w:*&<>,\s]+\s+([A-Za-z_]\w*)\s*\([^;{}]*\)\s*(?:const\s*)?\{", "function"),
        ]
        for number, line in enumerate(lines, 1):
            match = re.search(patterns[0][0], line)
            if match:
                add(number, "namespace", match.group(1), _line_signature(line))
                continue
            match = re.search(patterns[1][0], line)
            if match:
                add(number, match.group(0).split()[0], match.group(1), _line_signature(line))
                continue
            match = re.search(patterns[2][0], line)
            if match:
                add(number, "typedef", match.group(1), _line_signature(line))
                continue
            match = re.search(patterns[3][0], line)
            if match and match.group(1) not in {"if", "for", "while", "switch", "catch"}:
                add(number, "function", match.group(1), _line_signature(line))
        return symbols

    if ext in _CSS_EXTENSIONS:
        for number, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped or stripped.startswith("/*"):
                continue
            match = re.match(r"(@(?:media|keyframes|mixin|layer)\b[^{}]*)\s*\{?", stripped)
            if match:
                add(number, match.group(1).split()[0][1:], match.group(1))
            elif "{" in stripped and not stripped.startswith("@"):
                add(number, "selector", stripped.split("{", 1)[0].strip())
        return symbols

    if ext in _HTML_EXTENSIONS:
        for number, line in enumerate(lines, 1):
            heading = re.search(r"<(h[1-3])\b[^>]*>(.*?)</\1>", line, re.I)
            if heading:
                add(number, heading.group(1).lower(), re.sub(r"<[^>]+>", "", heading.group(2)).strip())
            for tag in ("script", "style", "template"):
                if re.search(rf"<{tag}\b", line, re.I):
                    add(number, tag, tag)
            element = re.search(r"<([A-Za-z][\w:-]*)\b[^>]*\bid\s*=\s*[\"']([^\"']+)", line, re.I)
            if element:
                add(number, "element", element.group(2), f"<{element.group(1)} id=\"{element.group(2)}\">")
        return symbols

    if ext in _MARKDOWN_EXTENSIONS:
        fenced = False
        for number, line in enumerate(lines, 1):
            if re.match(r"^\s*(```|~~~)", line):
                fenced = not fenced
                continue
            if not fenced:
                match = re.match(r"^\s*(#{1,3})\s+(.+?)\s*#*\s*$", line)
                if match:
                    add(number, f"h{len(match.group(1))}", match.group(2))
        return symbols

    return symbols


def _outline_for(ext: str, text: str) -> tuple[list[dict], SyntaxError | None]:
    if ext == ".py":
        try:
            return _python_outline(text), None
        except SyntaxError as error:
            return _python_regex_outline(text), error
    return _regex_outline(ext, text), None


def _format_symbol(item: dict, with_range: bool = False) -> str:
    prefix = "  " * item.get("indent", 0)
    suffix = f" L{item['line']}-L{item['end']}" if with_range else f" L{item['line']}"
    return f"{prefix}{item['kind']} {item['signature']}{suffix}"


def _read_code_file(path: Path) -> str:
    return read_text_file(path, SEARCH_MAX_FILE_BYTES)


def _walk_candidates(root: Path, start: Path, ignores: IgnoreRules):
    if start.is_dir():
        return _walk(root, start, ignores)
    return iter([(start, False, 0)])


# i18n: not-user-visible — prompt/tool-layer text.
def _git_command(root: Path, args: list[str], timeout: int = 10) -> str:
    executable = shutil.which("git")
    if not executable:
        return "未安装 Git。"
    try:
        check = _run([
            executable, "--no-optional-locks", "-c", "core.fsmonitor=false",
            "-C", str(root), "rev-parse", "--is-inside-work-tree",
        ], root, timeout)
        if check.returncode or check.stdout.strip() != "true":
            return "工作区不是 Git 仓库。"
        result = _run([
            executable, "--no-pager", "--no-optional-locks", "--literal-pathspecs",
            "-c", "core.quotePath=false", "-c", "core.fsmonitor=false", *args,
        ], root, timeout)
        return (result.stdout if result.returncode == 0 else result.stderr).strip() or "无结果。"
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"Git 查询失败：{error}"


def _safe_ref(ref: str) -> bool:
    return bool(ref) and not ref.startswith("-") and not any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 for char in ref
    )


def _mutation_result(ok: bool, **values) -> str:
    return json.dumps({"ok": ok, **values}, ensure_ascii=False)


# i18n: not-user-visible — prompt/tool-layer text.
def _validate_mutation_path(root: Path, value: str, label: str) -> Path:
    if not value:
        raise ValueError(f"{label}不能为空。")
    return resolve_path(root, value)


# i18n: not-user-visible — prompt/tool-layer text.
def coding_analysis_tools(workspace_root: Path, *, readonly: bool = False) -> list:
    """Bind code intelligence tools to one workspace."""
    from langchain_core.tools import tool

    root = resolve_path(workspace_root)

    @tool
    def code_outline(path: str, max_symbols: int = 120) -> str:
        """读取代码结构大纲，包含符号名称和行号范围。"""
        try:
            target = resolve_path(root, path)
            if not target.exists():
                return "文件不存在。"
            if not target.is_file():
                return "路径不是文件。"
            text = _read_code_file(target)
            symbols, syntax_error = _outline_for(target.suffix.lower(), text)
            limit = max(1, min(max_symbols, 500))
            lines = []
            if syntax_error is not None:
                lines.append(
                    f"注意：Python 语法错误（第 {syntax_error.lineno or '?'} 行："
                    f"{syntax_error.msg}），已回退到正则大纲。"
                )
            lines.extend(_format_symbol(item, target.suffix.lower() == ".py") for item in symbols[:limit])
            if len(symbols) > limit:
                lines.append("符号大纲已截断。")
            return "\n".join(lines) or "未找到符号。"
        except (OSError, ValueError, UnicodeError) as error:
            return f"读取代码大纲失败：{error}"

    @tool
    def find_symbols(query: str, path: str = "", max_results: int = 50) -> str:
        """按名称片段搜索仓库中的符号定义。"""
        if not query or "\n" in query or "\r" in query:
            return "请输入非空的单行符号查询。"
        try:
            start = resolve_path(root, path)
            ignores = IgnoreRules(root)
            relative_start = start.relative_to(root).as_posix()
            if start != root and ignores(relative_start, start.is_dir()):
                return "路径已被忽略。"
            if not start.exists():
                return "搜索路径不存在。"
            limit = max(1, min(max_results, 200))
            matches = []
            iterator = _walk_candidates(root, start, ignores)
            truncated = False
            while True:
                try:
                    candidate, is_dir, _ = next(iterator)
                except StopIteration as result:
                    truncated = bool(result.value)
                    break
                if is_dir:
                    continue
                try:
                    candidate = resolve_path(root, candidate)
                    if candidate.stat().st_size > SEARCH_MAX_FILE_BYTES or is_binary(candidate):
                        continue
                    text = _read_code_file(candidate)
                    symbols, _ = _outline_for(candidate.suffix.lower(), text)
                except (OSError, ValueError, UnicodeError):
                    continue
                relative = candidate.relative_to(root).as_posix()
                for item in symbols:
                    if query.casefold() in item["name"].casefold():
                        matches.append(
                            f"{relative}:{item['line']}: {item['kind']} {item['signature']}"
                        )
                        if len(matches) > limit:
                            break
                if len(matches) > limit:
                    break
            output = "\n".join(matches[:limit]) if matches else "未找到匹配符号。"
            if len(matches) > limit or truncated:
                output += "\n结果已截断，请缩小搜索范围。"
            return output
        except (OSError, ValueError) as error:
            return f"符号搜索失败：{error}"

    @tool
    def code_diagnostics(path: str = "", max_files: int = 200) -> str:
        """快速检查 Python、JSON、TOML 和 XML 文件的语法错误。"""
        try:
            start = resolve_path(root, path)
            ignores = IgnoreRules(root)
            if start != root and ignores(start.relative_to(root).as_posix(), start.is_dir()):
                return "路径已被忽略。"
            if not start.exists():
                return "检查路径不存在。"
            limit = max(1, min(max_files, 1000))
            iterator = _walk_candidates(root, start, ignores)
            issues, checked, truncated = [], 0, False
            while checked < limit:
                try:
                    candidate, is_dir, _ = next(iterator)
                except StopIteration as result:
                    truncated |= bool(result.value)
                    break
                if is_dir or candidate.suffix.lower() not in _DIAGNOSTIC_EXTENSIONS:
                    continue
                try:
                    candidate = resolve_path(root, candidate)
                    if candidate.stat().st_size > SEARCH_MAX_FILE_BYTES or is_binary(candidate):
                        continue
                    text = read_text_file(candidate, SEARCH_MAX_FILE_BYTES)
                except (OSError, ValueError, UnicodeError):
                    continue
                checked += 1
                relative = candidate.relative_to(root).as_posix()
                suffix = candidate.suffix.lower()
                try:
                    if suffix == ".py":
                        ast.parse(text)
                    elif suffix == ".json":
                        json.loads(text)
                    elif suffix == ".toml":
                        tomllib.loads(text)
                    else:
                        entity = re.search(r"<!ENTITY\b", text, re.I)
                        if entity:
                            line = text.count("\n", 0, entity.start()) + 1
                            col = entity.start() - text.rfind("\n", 0, entity.start())
                            raise ValueError(line, col, tr("禁止 ENTITY 声明。"))
                        ET.fromstring(text)
                except SyntaxError as error:
                    issues.append(f"{relative}:{error.lineno or 1}:{(error.offset or 1)}: "
                                  f"SyntaxError: {error.msg}")
                except json.JSONDecodeError as error:
                    issues.append(f"{relative}:{error.lineno}:{error.colno}: "
                                  f"JSONDecodeError: {error.msg}")
                except tomllib.TOMLDecodeError as error:
                    issues.append(f"{relative}:{getattr(error, 'lineno', 1)}:"
                                  f"{getattr(error, 'colno', 1)}: TOMLDecodeError: {error}")
                except ValueError as error:
                    line, col, message = error.args if len(error.args) == 3 else (1, 1, str(error))
                    issues.append(f"{relative}:{line}:{col}: XMLParseError: {message}")
                except ET.ParseError as error:
                    line, col = getattr(error, "position", (1, 1))
                    issues.append(f"{relative}:{line}:{col}: XMLParseError: {error}")
            if checked >= limit:
                try:
                    while True:
                        candidate, is_dir, _ = next(iterator)
                        if not is_dir and candidate.suffix.lower() in _DIAGNOSTIC_EXTENSIONS:
                            truncated = True
                            break
                except StopIteration as result:
                    truncated |= bool(result.value)
            if issues:
                output = "\n".join(issues)
                if truncated:
                    output += "\n检查结果已截断。"
                return output
            output = f"语法体检通过：已检查 {checked} 个文件，未发现语法错误。"
            if truncated:
                output += " 检查结果已截断。"
            return output
        except (OSError, ValueError) as error:
            return f"语法检查失败：{error}"

    @tool
    def git_show(ref: str = "HEAD", path: str = "", max_chars: int = 24000) -> str:
        """读取 Git 提交或对象的统计和补丁内容。"""
        if not _safe_ref(ref):
            return "Git 引用无效：不能为空、不能含空白或控制字符，也不能以 - 开头。"
        try:
            args = ["show", "--no-ext-diff", "--no-textconv", "--no-color", "--stat", "--patch", ref]
            if path:
                target = resolve_path(root, path)
                args += ["--", target.relative_to(root).as_posix()]
            result = _git_command(root, args)
            limit = max(1, min(max_chars, 200000))
            return result[:limit] + ("\n输出已截断。" if len(result) > limit else "")
        except (OSError, ValueError) as error:
            return f"Git 路径无效：{error}"

    @tool
    def git_blame(path: str, start_line: int = 1, end_line: int = 80) -> str:
        """读取文件指定行范围的 Git blame。"""
        try:
            if not path:
                return "文件路径不能为空。"
            target = resolve_path(root, path)
            if not target.exists():
                return "文件不存在。"
            if not target.is_file():
                return "路径不是普通文件。"
            start_line, end_line = int(start_line), int(end_line)
            if start_line < 1 or end_line < start_line:
                return "行范围无效：起始行必须至少为 1，结束行不能小于起始行。"
            if target.stat().st_size > SEARCH_MAX_FILE_BYTES or is_binary(target):
                return "文件是二进制或超过大小限制，不支持 Git blame。"
            data = target.read_bytes()
            total_lines = data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
            if total_lines == 0:
                return "文件为空，没有可供 blame 的行。"
            if start_line > total_lines:
                return f"起始行超出文件范围：文件共 {total_lines} 行。"
            end_line = min(end_line, start_line + 199, total_lines)
            relative = target.relative_to(root).as_posix()
            return _git_command(root, [
                "blame", "--no-progress", "-L", f"{start_line},{end_line}", "--", relative,
            ])
        except (OSError, ValueError, TypeError) as error:
            return f"Git 路径无效：{error}"

    tools = [code_outline, find_symbols, code_diagnostics, git_show, git_blame]
    if readonly:
        return tools

    @tool
    def move_file(source: str, destination: str, overwrite: bool = False) -> str:
        """在工作区内安全移动一个普通文件。"""
        try:
            source_path = _validate_mutation_path(root, source, "源路径")
            destination_path = _validate_mutation_path(root, destination, "目标路径")
            if not source_path.exists() or not source_path.is_file() or is_link(source_path):
                return _mutation_result(False, error="源路径必须是存在的普通文件。")
            if source_path == destination_path:
                return _mutation_result(False, error="源文件和目标文件不能相同。")
            if destination_path.exists() or destination_path.is_symlink():
                if is_link(destination_path):
                    return _mutation_result(False, error="目标路径不能是符号链接或 reparse point。")
                if destination_path.is_dir():
                    return _mutation_result(False, error="不能覆盖目标目录。")
                if not overwrite:
                    return _mutation_result(False, error="目标文件已存在，未启用覆盖。")
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            destination_path = resolve_path(root, destination)
            if destination_path.exists() and (is_link(destination_path) or destination_path.is_dir()):
                return _mutation_result(False, error="目标路径不能是目录或链接。")
            if destination_path.exists() and not overwrite:
                return _mutation_result(False, error="目标文件已存在，未启用覆盖。")
            try:
                os.replace(source_path, destination_path)
            except OSError:
                shutil.move(str(source_path), str(destination_path))
            return _mutation_result(
                True,
                source=source_path.relative_to(root).as_posix(),
                destination=destination_path.relative_to(root).as_posix(),
            )
        except (OSError, ValueError) as error:
            return _mutation_result(False, error=f"文件移动失败：{error}")

    @tool
    def copy_file(source: str, destination: str, overwrite: bool = False) -> str:
        """在工作区内安全复制一个普通文件。"""
        try:
            source_path = _validate_mutation_path(root, source, "源路径")
            destination_path = _validate_mutation_path(root, destination, "目标路径")
            if not source_path.exists() or not source_path.is_file() or is_link(source_path):
                return _mutation_result(False, error="源路径必须是存在的普通文件。")
            if source_path == destination_path:
                return _mutation_result(False, error="源文件和目标文件不能相同。")
            if destination_path.exists() or destination_path.is_symlink():
                if is_link(destination_path):
                    return _mutation_result(False, error="目标路径不能是符号链接或 reparse point。")
                if destination_path.is_dir():
                    return _mutation_result(False, error="不能覆盖目标目录。")
                if not overwrite:
                    return _mutation_result(False, error="目标文件已存在，未启用覆盖。")
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            destination_path = resolve_path(root, destination)
            if destination_path.exists() and (is_link(destination_path) or destination_path.is_dir()):
                return _mutation_result(False, error="目标路径不能是目录或链接。")
            if destination_path.exists() and not overwrite:
                return _mutation_result(False, error="目标文件已存在，未启用覆盖。")
            shutil.copy2(source_path, destination_path)
            return _mutation_result(
                True,
                source=source_path.relative_to(root).as_posix(),
                destination=destination_path.relative_to(root).as_posix(),
            )
        except (OSError, ValueError) as error:
            return _mutation_result(False, error=f"文件复制失败：{error}")

    return [*tools, move_file, copy_file]
