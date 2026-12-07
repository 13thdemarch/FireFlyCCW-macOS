from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from fireflyccw.coding.analysis import coding_analysis_tools


def bound(root: Path, readonly: bool = False):
    return {item.name: item for item in coding_analysis_tools(root, readonly=readonly)}


def invoke(root: Path, name: str, readonly: bool = False, **kwargs) -> str:
    return bound(root, readonly)[name].invoke(kwargs)


def test_python_outline_ast_and_truncation(tmp_path):
    source = """ALL_CAPS = 1
class Worker:
    def run(self, value: int = 1) -> int:
        return value

    async def wait(self):
        return None

def helper(name: str):
    return name
"""
    (tmp_path / "main.py").write_text(source, encoding="utf-8")
    output = invoke(tmp_path, "code_outline", path="main.py")
    assert "constant ALL_CAPS L1-L1" in output
    assert "class class Worker L2-L7" in output
    assert "method def run(self, value: int=1) -> int L3-L4" in output
    assert "method async def wait(self) L6-L7" in output
    assert "function def helper(name: str) L9-L10" in output
    assert "符号大纲已截断" in invoke(tmp_path, "code_outline", path="main.py", max_symbols=2)


def test_broken_python_outline_falls_back_to_regex(tmp_path):
    (tmp_path / "broken.py").write_text(
        "VALUE = 1\nclass Broken:\n    def method(self):\n        return (\ndef helper():\n",
        encoding="utf-8",
    )
    output = invoke(tmp_path, "code_outline", path="broken.py")
    assert "Python 语法错误" in output and "第 4 行" in output
    assert "class Broken" in output
    assert "method" in output and "helper" in output


@pytest.mark.parametrize(
    ("filename", "source", "expected"),
    [
        ("main.ts", "export class App {}\nexport const load = async () => 1;\ninterface User {}\ntype ID = string;\n", ["class App", "function export const load", "interface User", "type ID"]),
        ("main.go", "type Config struct {}\ntype Handler interface {}\nfunc (h Handler) Serve() {}\nconst Name = \"x\"\n", ["struct type Config", "interface type Handler", "method func (h Handler) Serve()", "constant const Name"]),
        ("main.rs", "pub struct User {}\nasync fn load() {}\ntrait Readable {}\nimpl User {}\n", ["struct User", "function async fn load()", "trait Readable", "impl User"]),
        ("main.css", "@media screen {}\n@keyframes fade {}\n.button { color: red; }\n", ["media @media screen", "keyframes @keyframes fade", "selector .button"]),
        ("index.html", "<h1>Title</h1>\n<div id=\"app\"></div>\n<script></script>\n", ["h1 Title", "element <div id=\"app\">", "script script"]),
    ],
)
def test_structural_language_outlines(tmp_path, filename, source, expected):
    (tmp_path / filename).write_text(source, encoding="utf-8")
    output = invoke(tmp_path, "code_outline", path=filename)
    for item in expected:
        assert item in output


def test_markdown_outline_skips_fences(tmp_path):
    (tmp_path / "README.md").write_text(
        "# One\n## Two\n~~~python\n# Hidden\n~~~\n### Three\n", encoding="utf-8",
    )
    output = invoke(tmp_path, "code_outline", path="README.md")
    assert "h1 One" in output and "h2 Two" in output and "h3 Three" in output
    assert "Hidden" not in output


def test_find_symbols_filters_and_bounds(tmp_path):
    (tmp_path / ".gitignore").write_text("ignored.py\nignored_dir/\n", encoding="utf-8")
    (tmp_path / "main.py").write_text("class MainThing:\n    def helper(self): pass\n", encoding="utf-8")
    (tmp_path / "other.py").write_text("def helper_two(): pass\n", encoding="utf-8")
    (tmp_path / "ignored.py").write_text("class IgnoredThing: pass\n", encoding="utf-8")
    (tmp_path / "ignored_dir").mkdir()
    (tmp_path / "ignored_dir" / "x.py").write_text("class IgnoredDir: pass\n", encoding="utf-8")
    (tmp_path / "binary.bin").write_bytes(b"\x00class BinaryThing")
    (tmp_path / "large.py").write_bytes(b"class TooLarge:\n" + b"x" * (1024 * 1024))
    output = invoke(tmp_path, "find_symbols", query="HELPER")
    assert "main.py:2" in output and "other.py:1" in output
    assert "ignored.py" not in output and "IgnoredDir" not in output and "TooLarge" not in output
    assert "main.py" in invoke(tmp_path, "find_symbols", query="main", path="main.py")
    bounded = invoke(tmp_path, "find_symbols", query="helper", max_results=1)
    assert len(bounded.splitlines()) == 2 and "截断" in bounded


def test_diagnostics_clean_and_all_supported_errors(tmp_path):
    (tmp_path / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    (tmp_path / "bad.json").write_text("{bad", encoding="utf-8")
    (tmp_path / "bad.toml").write_text("a = [", encoding="utf-8")
    (tmp_path / "bad.xml").write_text("<root>", encoding="utf-8")
    (tmp_path / "entity.svg").write_text("<!ENTITY x SYSTEM 'file:///tmp/x'>", encoding="utf-8")
    output = invoke(tmp_path, "code_diagnostics")
    assert "bad.py:1:" in output and "SyntaxError" in output
    assert "bad.json:1:" in output and "JSONDecodeError" in output
    assert "bad.toml:1:" in output and "TOMLDecodeError" in output
    assert "bad.xml:1:" in output and "XMLParseError" in output
    assert "entity.svg:1:" in output and "ENTITY" in output

    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "one.py").write_text("x = 1\n", encoding="utf-8")
    (clean / "two.json").write_text("{}\n", encoding="utf-8")
    assert invoke(clean, "code_diagnostics") == "语法体检通过：已检查 2 个文件，未发现语法错误。"
    (clean / "three.py").write_text("y = 2\n", encoding="utf-8")
    assert "检查结果已截断" in invoke(clean, "code_diagnostics", max_files=1)


def test_file_copy_move_guards_and_readonly_omission(tmp_path):
    (tmp_path / "source.txt").write_text("source", encoding="utf-8")
    tools = bound(tmp_path)
    copied = json.loads(tools["copy_file"].invoke({
        "source": "source.txt", "destination": "nested/copy.txt",
    }))
    assert copied["ok"] and (tmp_path / "nested/copy.txt").read_text() == "source"
    guarded = json.loads(tools["copy_file"].invoke({
        "source": "source.txt", "destination": "nested/copy.txt",
    }))
    assert not guarded["ok"]
    overwritten = json.loads(tools["copy_file"].invoke({
        "source": "source.txt", "destination": "nested/copy.txt", "overwrite": True,
    }))
    assert overwritten["ok"]
    (tmp_path / "dir").mkdir()
    assert not json.loads(tools["copy_file"].invoke({
        "source": "source.txt", "destination": "dir",
    }))["ok"]
    moved = json.loads(tools["move_file"].invoke({
        "source": "source.txt", "destination": "moved/out.txt",
    }))
    assert moved["ok"] and not (tmp_path / "source.txt").exists()
    assert not json.loads(tools["copy_file"].invoke({
        "source": "../outside", "destination": "x",
    }))["ok"]
    assert "copy_file" not in {item.name for item in coding_analysis_tools(tmp_path, readonly=True)}
    if hasattr(os, "symlink"):
        try:
            (tmp_path / "link.txt").symlink_to(tmp_path / "moved/out.txt")
        except OSError:
            pass
        else:
            assert not json.loads(tools["copy_file"].invoke({
                "source": "link.txt", "destination": "link-copy.txt",
            }))["ok"]


def git_run(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [shutil.which("git"), "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
             "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"},
    )


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is not installed")
def test_git_show_and_blame(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "file.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    git_run(repo, "init")
    git_run(repo, "add", ".")
    git_run(repo, "commit", "-m", "initial")
    (repo / "file.txt").write_text("one\nchanged\nthree\n", encoding="utf-8")
    git_run(repo, "add", ".")
    git_run(repo, "commit", "-m", "changed")
    tools = bound(repo)
    shown = tools["git_show"].invoke({"ref": "HEAD", "path": "file.txt", "max_chars": 20})
    assert "输出已截断" in shown
    assert "changed" in tools["git_show"].invoke({"ref": "HEAD", "path": "file.txt"})
    blame = tools["git_blame"].invoke({"path": "file.txt"})
    assert "one" in blame and "changed" in blame
    assert "无效" in tools["git_show"].invoke({"ref": "-x"})
    assert "无效" in tools["git_show"].invoke({"ref": "bad ref"})
    assert "无效" in tools["git_show"].invoke({"ref": ""})
    assert "路径" in tools["git_show"].invoke({"ref": "HEAD", "path": "../file.txt"})
    assert "范围" in tools["git_blame"].invoke({"path": "file.txt", "start_line": 2, "end_line": 1})


@pytest.mark.skipif(shutil.which("git") is None, reason="Git is not installed")
def test_git_blame_short_and_large_ranges(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    content = "".join(f"{index}\n" for index in range(250))
    (repo / "many.txt").write_text(content, encoding="utf-8")
    git_run(repo, "init")
    git_run(repo, "add", ".")
    git_run(repo, "commit", "-m", "many")
    tools = bound(repo)
    assert len(tools["git_blame"].invoke({
        "path": "many.txt", "start_line": 1, "end_line": 1000,
    }).splitlines()) == 200
    (repo / "short.txt").write_text("only\n", encoding="utf-8")
    git_run(repo, "add", ".")
    git_run(repo, "commit", "-m", "short")
    assert "only" in tools["git_blame"].invoke({"path": "short.txt"})
    assert "超出" in tools["git_blame"].invoke({"path": "short.txt", "start_line": 2})
