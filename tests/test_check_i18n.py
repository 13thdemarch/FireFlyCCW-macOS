"""Tests for the translation checker (``scripts/check_i18n.py``).

Each test builds a tiny ``src/fireflyccw`` tree in a temporary directory and
runs the checker against it, so a failure names the file and line the way the
real gate does.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts import check_i18n

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = "from fireflyccw.i18n import tr\n"


class CheckerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="check-i18n-"))
        self.addCleanup(shutil.rmtree, self.root)

    def make_tree(self, catalog: object, files: dict[str, str]) -> Path:
        i18n_dir = self.root / "src" / "fireflyccw" / "i18n"
        i18n_dir.mkdir(parents=True)
        if isinstance(catalog, str):
            text = catalog
        else:
            text = json.dumps(catalog, ensure_ascii=False, indent=2)
        (i18n_dir / "en-US.json").write_text(text, encoding="utf-8")
        for relative, content in files.items():
            path = self.root / "src" / "fireflyccw" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return self.root

    def run_checker(self, *extra: str) -> tuple[int, str]:
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = check_i18n.main(["--root", str(self.root), *extra])
        return code, out.getvalue() + err.getvalue()

    def assert_finding(self, output: str, *needles: str) -> None:
        for needle in needles:
            self.assertIn(needle, output)

    # -- catalogue structure ---------------------------------------------
    def test_missing_key(self) -> None:
        self.make_tree(
            {"已有": "Existing"},
            {"sample.py": PROGRAM + 'MESSAGE = tr("未翻译")\n'},
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "missing", "未翻译", "sample.py:2")

    def test_orphan_key(self) -> None:
        self.make_tree(
            {"孤儿": "Orphan"},
            {"sample.py": "VALUE = 1\n"},
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "orphan", "孤儿")

    def test_cjk_value(self) -> None:
        self.make_tree(
            {"保存": "保存"},
            {"sample.py": PROGRAM + 'MESSAGE = tr("保存")\n'},
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "保存", "CJK")

    def test_placeholder_mismatch(self) -> None:
        self.make_tree(
            {"删除 {count} 项": "Delete items"},
            {"sample.py": PROGRAM + 'MESSAGE = tr("删除 {count} 项", count=1)\n'},
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "placeholder", "删除 {count} 项")

    def test_unsorted_keys(self) -> None:
        self.make_tree(
            '{"b": "B", "a": "A"}',
            {"sample.py": PROGRAM + 'B = tr("b")\nA = tr("a")\n'},
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "sorted")

    def test_duplicate_keys(self) -> None:
        self.make_tree(
            '{"a": "A", "a": "B"}',
            {"sample.py": PROGRAM + 'A = tr("a")\n'},
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "duplicate", "'a'")

    # -- sinks ------------------------------------------------------------
    def test_untranslated_sink_literal(self) -> None:
        self.make_tree(
            {"窗口标题": "Window title"},
            {
                "widget.py": (
                    "class Widget:\n"
                    "    def __init__(self):\n"
                    '        self.setWindowTitle("窗口标题")\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "widget.py:3", "窗口标题")

    def test_pragma_exempts_sink_literal(self) -> None:
        self.make_tree(
            {},
            {
                "widget.py": (
                    "def build(widget):\n"
                    "    # i18n: not-user-visible — fixture\n"
                    '    widget.setWindowTitle("窗口标题")\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 0, output)
        self.assertIn("i18n ok", output)

    def test_ascii_sink_is_reported(self) -> None:
        self.make_tree(
            {},
            {
                "widget.py": (
                    "def build(widget):\n"
                    '    widget.setText("Error: file not found")\n'
                    '    widget.setToolTip("Clear cache")\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "widget.py:2", "Error: file not found")
        self.assert_finding(output, "widget.py:3", "Clear cache")

    def test_structural_strings_are_exempt(self) -> None:
        self.make_tree(
            {},
            {
                "widget.py": (
                    "def build(widget):\n"
                    '    widget.setText("")\n'
                    '    widget.setText("3")\n'
                    '    widget.setText("Ctrl+N")\n'
                    '    widget.setText("%s")\n'
                    '    widget.setText("%1$s")\n'
                    '    widget.setText("{0}")\n'
                    '    widget.setText("{name}")\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 0, output)
        self.assertIn("i18n ok", output)

    def test_i18n_directory_is_skipped(self) -> None:
        self.make_tree(
            {},
            {
                "i18n/loader.py": (
                    "def build(widget):\n"
                    '    widget.setText("Error: file not found")\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 0, output)

    def test_unnamed_placeholder_mismatch_is_reported(self) -> None:
        self.make_tree(
            {"Delete {}": "Delete"},
            {"sample.py": PROGRAM + 'MESSAGE = tr("Delete {}")\n'},
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "placeholder", "Delete {}")

    def test_pragma_does_not_cover_if_body(self) -> None:
        self.make_tree(
            {},
            {
                "widget.py": (
                    "def build(widget):\n"
                    "    # i18n: not-user-visible — scoped to the if\n"
                    "    if True:\n"
                    '        widget.setText("Error: file not found")\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "widget.py:4", "Error: file not found")

    def test_pragma_does_not_leak_from_previous_statement(self) -> None:
        self.make_tree(
            {},
            {
                "widget.py": (
                    "def build(widget):\n"
                    "    marker = 1  # i18n: not-user-visible — unrelated\n"
                    '    widget.setText("Error: file not found")\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "widget.py:3", "Error: file not found")

    def test_translated_sink_literal_is_exempt(self) -> None:
        self.make_tree(
            {"窗口标题": "Window title"},
            {
                "widget.py": (
                    PROGRAM
                    + "def build(widget):\n"
                    '    widget.setWindowTitle(tr("窗口标题"))\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 0, output)
        self.assert_finding(output, "1 tr() sites")

    def test_untranslated_exception_literal_is_reported(self) -> None:
        self.make_tree(
            {},
            {
                "guard.py": (
                    "def check(value):\n"
                    "    if not value:\n"
                    '        raise ValueError("保存失败")\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 1)
        self.assert_finding(output, "guard.py:3", "untranslated UI string", "保存失败")

    def test_translated_exception_literal_is_exempt(self) -> None:
        self.make_tree(
            {"保存失败": "Save failed"},
            {
                "guard.py": (
                    PROGRAM
                    + "def check(value):\n"
                    "    if not value:\n"
                    '        raise ValueError(tr("保存失败"))\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 0, output)
        self.assertIn("i18n ok", output)

    def test_pragma_exempts_exception_literal(self) -> None:
        self.make_tree(
            {},
            {
                "guard.py": (
                    "def check(value):\n"
                    "    if not value:\n"
                    '        raise ValueError("保存失败")  # i18n: not-user-visible — invariant\n'
                )
            },
        )
        code, output = self.run_checker()
        self.assertEqual(code, 0, output)
        self.assertIn("i18n ok", output)

    # -- the real repository ---------------------------------------------
    def test_repository_is_clean(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(
            io.StringIO()
        ):
            code = check_i18n.main(["--root", str(ROOT)])
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn("i18n ok:", out.getvalue())


if __name__ == "__main__":
    unittest.main()
