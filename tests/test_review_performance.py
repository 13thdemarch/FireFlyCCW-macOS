"""Protocol and operation-count regressions for review package A."""

import json
import os
import re
import sqlite3
import unittest
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication

from fireflyccw.review import documents
from fireflyccw.review import store as module
from fireflyccw.review import bridge as bridge_module
from fireflyccw.review.bridge import ReviewBridge
from tests.test_review_agent import docx_bytes


class ParsePerformanceTests(unittest.TestCase):
    def test_parse_preserves_full_units_offsets_headings_and_line_numbers(self):
        texts = [
            "\n \t# 标题\n续行\n \t\n正文甲\n正文乙\n\n\\subsection*{小节}\n\n尾段\n",
            "\r\n \t# 标题\r\n续行\r\n \t\r\n正文甲\r\n正文乙\r\n\r\n尾段",
            "\n\n重复\n\n重复\r\n\r\n\\section{节}\r\n行内\v换页\f仍在段内\n\n尾段\r",
            " \t\r\n\n",
        ]
        for text in texts:
            expected, heading = [], ""
            for match in re.finditer(r"\S[\s\S]*?(?=(?:\r?\n)[ \t]*(?:\r?\n)|\Z)", text):
                value = match.group()
                is_heading = bool(re.match(r"#{1,6}\s|\\(?:sub)*section\*?\{", value))
                if is_heading:
                    heading = value.splitlines()[0]
                line = text.count("\n", 0, match.start()) + 1
                end_line = line + value.count("\n")
                expected.append({
                    "id": f"u{len(expected) + 1}",
                    "kind": "heading" if is_heading else "paragraph",
                    "text": value, "start": match.start(), "end": match.end(),
                    "location": f"第 {line}–{end_line} 行" if line != end_line else f"第 {line} 行",
                    "heading": heading,
                })
            for encoding in ("utf-8", "utf-8-sig", "gb18030"):
                for suffix in (".md", ".markdown", ".txt", ".tex", ".latex"):
                    with self.subTest(text=text, encoding=encoding, suffix=suffix):
                        data = text.encode(encoding)
                        self.assertEqual(documents.parse(data, suffix, allow_empty=True), {
                            "units": expected, "encoding": documents.decode(data)[1], "note": "",
                        })
                        for unit in expected:
                            self.assertEqual(text[unit["start"]:unit["end"]], unit["text"])

    def test_line_number_counting_scans_no_overlapping_source_prefixes(self):
        ranges = []

        class CountedText(str):
            def count(self, sub, start=0, end=None):
                end = len(self) if end is None else end
                if sub == "\n":
                    ranges.append((start, end))
                return super().count(sub, start, end)

        text = CountedText("\n" + "段落\r\n续行\r\n \t\r\n" * 6000)
        with patch.object(documents, "decode", return_value=(text, "utf-8")):
            parsed = documents.parse(b"instrumented", ".txt")
        self.assertEqual(len(parsed["units"]), 6000)
        self.assertEqual(parsed["units"][-1]["location"], "第 17999–18000 行")
        self.assertLessEqual(sum(end - start for start, end in ranges), len(text))
        self.assertTrue(all(right[0] >= left[1] for left, right in zip(ranges, ranges[1:])))

    def test_empty_and_size_validation_are_unchanged(self):
        with self.assertRaisesRegex(ValueError, "没有可审阅"):
            documents.parse(b"\n \t", ".txt")
        self.assertEqual(documents.parse(b"", ".txt", allow_empty=True)["units"], [])
        with self.assertRaisesRegex(ValueError, "200000"):
            documents.parse(b"x" * 200001, ".txt")


class ReviewPerformanceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="firefly-review-package-a-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = module.ReviewStore(self.root, "review")

    def write(self, name, data):
        path = self.store.files_root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    @staticmethod
    def parsed_docx(data, **kwargs):
        return {"units": [
            {"text": paragraph["text"], "location": f"表格 · /body/tbl[1]/p[{index}]"}
            for index, paragraph in enumerate(module._docx_profile(data), 1)
        ]}

    def test_change_calls_line_diff_once_for_every_text_change_kind(self):
        cases = [
            (None, b"new\n", "added"), (b"old\n", None, "deleted"),
            (b"first\nold\nlast\n", b"first\nnew\nlast\n", "modified"),
            (None, b"", "added"), (b"", None, "deleted"),
            (b"same", b"same", "unchanged"), (None, None, "unchanged"),
            (b"same\n", b"same\r\n", "unchanged"),
        ]
        for before, after, kind in cases:
            with self.subTest(before=before, after=after), \
                    patch.object(module, "_line_diff", wraps=module._line_diff) as diff:
                actual, value = self.store._change("paper.txt", before, after)
                self.assertEqual(actual, kind)
                self.assertEqual(diff.call_count, 0 if before == after else 1)
                if before == after:
                    self.assertEqual(value, {})
                else:
                    self.assertEqual(len(value["hunks"]), len(value["sentence_changes"]))

    def test_docx_diff_reuses_hunks_and_retains_paragraph_locations_and_format_changes(self):
        before = docx_bytes(["原文", "保留"])
        after = docx_bytes(["新文", "保留", "新增"], bold=True)
        with patch.object(module, "parse_docx", side_effect=self.parsed_docx), \
                patch.object(module, "_line_diff", wraps=module._line_diff) as diff:
            kind, change = self.store._change("paper.docx", before, after)
        self.assertEqual(diff.call_count, 1)
        self.assertEqual(kind, "modified")
        self.assertEqual(change["sentence_changes"], [
            {"kind": "modified", "before": "原文", "after": "新文", "location": "表格 · /body/tbl[1]/p[1]"},
            {"kind": "added", "before": "", "after": "新增", "location": "表格 · /body/tbl[1]/p[3]"},
        ])
        self.assertTrue(change["format_changes"])
        self.assertTrue(all(hunk["hunk_rejectable"] is False for hunk in change["hunks"]))
        for old, new, expected in (
            (before, docx_bytes(["原文", "保留"], bold=True), "modified"),
            (None, after, "added"), (before, None, "deleted"),
        ):
            with self.subTest(kind=expected), \
                    patch.object(module, "parse_docx", side_effect=self.parsed_docx), \
                    patch.object(module, "_line_diff", wraps=module._line_diff) as diff:
                kind, value = self.store._change("paper.docx", old, new)
                self.assertEqual(diff.call_count, 1)
                self.assertEqual(kind, expected)
                if old and new:
                    self.assertEqual(value["hunks"], [])
                    self.assertEqual(value["sentence_changes"], [])
                    self.assertTrue(value["format_changes"])

    def test_docx_changes_map_hunks_to_units_after_embedded_newlines(self):
        before_units = [
            {"text": "first\ncontinued", "location": "unit 1"},
            {"text": "old", "location": "unit 2"},
        ]
        after_units = [
            {"text": "first\ncontinued", "location": "unit 1"},
            {"text": "new", "location": "unit 2"},
        ]
        with patch.object(module, "parse_docx", side_effect=[
            {"units": before_units}, {"units": after_units},
        ]), patch.object(module, "_docx_profile", return_value=[]), \
                patch.object(module, "_docx_sections", return_value=[]), \
                patch.object(module, "_docx_style_digest", return_value="same"):
            changes, _, old_text, new_text, _ = module._docx_changes(b"before", b"after")
        self.assertEqual(old_text, "first\ncontinued\nold")
        self.assertEqual(new_text, "first\ncontinued\nnew")
        self.assertEqual(changes[0]["location"], "unit 2")

    def test_segments_threshold_is_combined_character_count_strictly_over_4000(self):
        for old_size, new_size in ((1999, 2000), (2000, 2000), (2001, 2000),
                                   (0, 4000), (0, 4001), (4000, 0), (4001, 0)):
            with self.subTest(old=old_size, new=new_size):
                before, after = "甲" * old_size, "乙" * new_size
                with patch.object(module, "_segments", wraps=module._segments) as segments:
                    _, change = self.store._change("paper.txt", before.encode(), after.encode())
                hunk = change["hunks"][0]
                self.assertEqual(hunk["before"], before)
                self.assertEqual(hunk["after"], after)
                self.assertEqual((hunk["before_start"], hunk["before_end"]), (1, bool(old_size)))
                self.assertEqual((hunk["after_start"], hunk["after_end"]), (1, bool(new_size)))
                self.assertTrue(hunk["hunk_rejectable"])
                if old_size + new_size > 4000:
                    segments.assert_not_called()
                    self.assertEqual(hunk["segments"], [])
                else:
                    segments.assert_called_once_with(before, after)
                    self.assertTrue(hunk["segments"])

    def make_changes(self):
        original = "原文\r\n第二行\r\n".encode("utf-8-sig")
        deleted = "删除前。\n".encode("gb18030")
        self.write("modified.txt", original)
        self.write("nested/deleted.txt", deleted)
        self.write("stable.txt", b"stable")
        run = self.store.begin_run()
        self.write("modified.txt", "新文".encode())
        self.write("added.txt", b"new")
        (self.store.files_root / "nested/deleted.txt").unlink()
        (self.store.files_root / "nested").rmdir()
        self.store.scan_run(run)
        return run, {"modified.txt": original, "nested/deleted.txt": deleted, "stable.txt": b"stable"}

    @contextmanager
    def trace(self):
        queries = []
        connect = self.store.connect

        @contextmanager
        def traced_connect():
            with connect() as db:
                db.set_trace_callback(queries.append)
                yield db

        with patch.object(self.store, "connect", traced_connect):
            yield queries

    def test_set_all_status_one_transaction_one_payload_without_blobs_or_disk_changes(self):
        run, _ = self.make_changes()
        other = self.store.begin_run()
        self.write("modified.txt", b"another edit")
        other_payload = self.store.scan_run(other)
        # Include a format-only change with no hunks, as in a DOCX review.
        with self.store.connect() as db:
            db.execute("INSERT INTO review_files(run_id,path,change_type,diff_json) VALUES (?,?,?,?)",
                       (run, "format.docx", "modified", json.dumps({
                           "hunks": [], "format_changes": [{"location": "DOCX 第 1 个段落"}],
                           "status": "pending",
                       })))
        files = self.store.current_files()
        original = self.store.run_payload(run)
        self.store.set_file_status(run, "modified.txt", "accepted")
        with self.trace() as queries, \
                patch.object(self.store, "run_payload", wraps=self.store.run_payload) as payload, \
                patch.object(self.store, "set_file_status", side_effect=AssertionError("per-file update")), \
                patch.object(Path, "open", side_effect=AssertionError("content read")):
            accepted = self.store.set_all_status(run, "accepted")
            payload.assert_called_once_with(run)
        self.assertEqual(sum(query.startswith("BEGIN") for query in queries), 1)
        self.assertEqual(queries.count("COMMIT"), 1)
        self.assertFalse(any("before_data" in query or "after_data" in query for query in queries))
        self.assertEqual(accepted["change_count"], 4)
        self.assertEqual(accepted["pending_files"], 0)
        self.assertEqual(accepted["pending_hunks"], 0)
        for change in original["changes"]:
            change["status"] = "accepted"
            for hunk in change.get("hunks", []):
                hunk["status"] = "accepted"
        original["pending_files"] = original["pending_hunks"] = 0
        self.assertEqual(accepted, original)
        self.assertEqual(self.store.current_files(), files)
        self.assertEqual(self.store.run_payload(other), other_payload)
        with self.store.connect() as db:
            self.assertEqual(db.execute(
                "SELECT diff_json FROM review_files WHERE run_id=? AND path='stable.txt'", (run,),
            ).fetchone()[0], "{}")
        self.assertEqual(module.ReviewStore(self.root, "review").run_payload(run), accepted)
        reset = self.store.set_all_status(run, "pending")
        self.assertEqual(reset["pending_files"], 4)
        self.assertEqual(reset["pending_hunks"], 3)

    def test_set_all_status_rolls_back_all_updates_on_failure(self):
        run, _ = self.make_changes()
        before = self.store.run_payload(run)
        with self.store.connect() as db:
            db.execute("""CREATE TRIGGER fail_bulk BEFORE UPDATE OF diff_json ON review_files
                          WHEN NEW.path='modified.txt'
                          BEGIN SELECT RAISE(ABORT, 'injected failure'); END""")
        with self.trace() as queries, \
                patch.object(self.store, "run_payload", wraps=self.store.run_payload) as payload:
            with self.assertRaisesRegex(sqlite3.IntegrityError, "injected failure"):
                self.store.set_all_status(run, "accepted")
            payload.assert_not_called()
        self.assertEqual(queries.count("ROLLBACK"), 1)
        self.assertNotIn("COMMIT", queries)
        self.assertEqual(self.store.run_payload(run), before)

    def test_bulk_empty_run_and_missing_status_run_preserve_payload_contract(self):
        run = self.store.begin_run()
        expected = self.store.run_payload(run)
        with patch.object(self.store, "run_payload", wraps=self.store.run_payload) as payload:
            self.assertEqual(self.store.set_all_status(run, "accepted"), expected)
            payload.assert_called_once_with(run)
        self.write("unscanned.txt", b"not in the selected review")
        with patch.object(self.store, "scan_run", side_effect=AssertionError("empty batch scan")):
            self.assertEqual(self.store.reject_all_files(run), expected)
            self.assertIsNone(self.store.reject_all_files("missing"))
        self.assertIsNone(self.store.set_all_status("missing", "accepted"))

    def test_large_hunk_retains_line_counts_and_can_be_rejected_exactly(self):
        before = ("开头\r\n" + "甲" * 4001 + "\r\n结尾\r\n").encode("utf-8-sig")
        target = self.write("large.txt", before)
        run = self.store.begin_run()
        target.write_bytes(before.replace("甲".encode(), "乙".encode()))
        payload = self.store.scan_run(run)
        self.assertEqual(payload["added_lines"], 1)
        self.assertEqual(payload["deleted_lines"], 1)
        self.assertEqual(payload["pending_hunks"], 1)
        hunk = payload["changes"][0]["hunks"][0]
        self.assertEqual(hunk["segments"], [])
        self.assertEqual(hunk["before_context"], ["开头"])
        self.assertEqual(hunk["after_context"], ["开头"])
        self.assertEqual(self.store.reject_hunk(run, "large.txt", 0)["changes"], [])
        self.assertEqual(target.read_bytes(), before)

    def test_reject_all_restores_every_file_before_one_scan_and_one_payload(self):
        run, originals = self.make_changes()
        self.store.set_file_status(run, "modified.txt", "accepted")
        scan_run = self.store.scan_run

        def scan_after_restoration(*args, **kwargs):
            self.assertEqual(self.store.current_files(), originals)
            return scan_run(*args, **kwargs)

        with patch.object(self.store, "scan_run", side_effect=scan_after_restoration) as scan, \
                patch.object(self.store, "run_payload", wraps=self.store.run_payload) as payload, \
                patch.object(self.store, "reject_file", side_effect=AssertionError("per-file scan")):
            restored = self.store.reject_all_files(run)
            self.assertEqual(scan.call_count, 1)
            payload.assert_called_once_with(run)
        self.assertEqual(restored["changes"], [])
        for key in ("change_count", "added_lines", "deleted_lines", "pending_files", "pending_hunks"):
            self.assertEqual(restored[key], 0)
        self.assertEqual(module.ReviewStore(self.root, "review").run_payload(run), restored)
        self.assertFalse(list(self.store.files_root.rglob("*.firefly-review-tmp")))

    def test_reject_all_invalidates_stat_cache_even_when_restored_stamp_is_identical(self):
        target = self.write("same-size.txt", b"old")
        run = self.store.begin_run()
        target.write_bytes(b"new")
        self.store.scan_run(run)
        stamp = target.stat()
        atomic_write = self.store._atomic_write

        def same_stamp(path, data):
            atomic_write(path, data)
            os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

        with patch.object(self.store, "_atomic_write", side_effect=same_stamp):
            self.assertEqual(self.store.reject_all_files(run)["changes"], [])
        self.assertEqual(target.read_bytes(), b"old")

    def test_reject_all_restores_docx_bytes_without_parsing_or_partial_hunk_restore(self):
        original = docx_bytes(["原文"])
        target = self.write("paper.docx", original)
        run = self.store.begin_run()
        target.write_bytes(docx_bytes(["新文"], bold=True))
        with patch.object(module, "parse_docx", side_effect=self.parsed_docx):
            self.store.scan_run(run)
        with patch.object(module, "parse_docx", side_effect=AssertionError("restoration parsed DOCX")):
            self.assertEqual(self.store.reject_all_files(run)["changes"], [])
        self.assertEqual(target.read_bytes(), original)

    def test_reject_all_rejects_invalid_record_path_without_touching_outside_file(self):
        run = self.store.begin_run()
        outside = self.store.folder / "outside.txt"
        outside.write_bytes(b"keep")
        with self.store.connect() as db:
            db.execute("INSERT INTO review_files(run_id,path,before_data,change_type) VALUES (?,?,?,?)",
                       (run, "../outside.txt", b"replace", "modified"))
        with self.assertRaisesRegex(ValueError, "路径无效"):
            self.store.reject_all_files(run)
        self.assertEqual(outside.read_bytes(), b"keep")

    def test_reject_all_partial_io_failure_preserves_error_and_reconciles_restored_files(self):
        self.write("a.txt", b"old a")
        self.write("b.txt", b"old b")
        run = self.store.begin_run()
        self.write("a.txt", b"new a")
        self.write("b.txt", b"new b")
        self.store.scan_run(run)
        atomic_write = self.store._atomic_write

        def fail_second(path, data):
            if path.name == "b.txt":
                raise OSError("injected write failure")
            atomic_write(path, data)

        with patch.object(self.store, "_atomic_write", side_effect=fail_second), \
                patch.object(self.store, "scan_run", wraps=self.store.scan_run) as scan:
            with self.assertRaisesRegex(OSError, "injected write failure"):
                self.store.reject_all_files(run)
            self.assertEqual(scan.call_count, 1)
        self.assertEqual((self.store.files_root / "a.txt").read_bytes(), b"old a")
        self.assertEqual((self.store.files_root / "b.txt").read_bytes(), b"new b")
        self.assertEqual([c["path"] for c in self.store.run_payload(run)["changes"]], ["b.txt"])

    def test_reject_all_reconciliation_failure_does_not_hide_original_restore_error(self):
        run, _ = self.make_changes()
        error = OSError("original restore failure")
        scan_error = sqlite3.OperationalError("scan failed too")
        with patch.object(self.store, "_restore_file", side_effect=error), \
                patch.object(self.store, "scan_run", side_effect=scan_error) as scan:
            with self.assertRaisesRegex(OSError, "original restore failure") as raised:
                self.store.reject_all_files(run)
        self.assertIs(raised.exception, error)
        self.assertIs(raised.exception.__cause__, scan_error)
        scan.assert_called_once_with(run, include_payload=False)


class ReviewBridgeBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = SimpleNamespace(busy_id=None, active_project="project", publish=Mock())
        self.parent = QObject()
        self.bridge = ReviewBridge(self.owner, self.parent)
        self.addCleanup(self.bridge.timer.stop)
        self.store = Mock()
        self.store.latest_run_id.return_value = "latest"
        self.bridge.project = Mock(return_value="project")
        self.bridge.store = Mock(return_value=self.store)
        self.bridge._stores["project"] = self.store
        self.bridge.active_runs["project"] = "active"
        self.bridge.selected_runs["project"] = "selected"
        self.changed = Mock()
        self.bridge.changed.connect(self.changed)

    def test_bulk_slots_route_once_keep_selection_precedence_and_invalidate_caches(self):
        for method, operation in (("acceptAll", "set_all_status"), ("rejectAll", "reject_all_files")):
            for selected, active, expected in ((True, True, "selected"), (False, True, "active"),
                                                (False, False, "latest")):
                with self.subTest(method=method, run=expected):
                    self.bridge.selected_runs = {"project": "selected"} if selected else {}
                    self.bridge.active_runs = {"project": "active"} if active else {}
                    self.bridge._pending_counts["project"] = 123
                    self.bridge._preview_files[self.store] = ([], False)
                    self.changed.reset_mock()
                    self.owner.publish.reset_mock()
                    self.store.reset_mock()
                    getattr(self.bridge, method)()
                    args = (expected, "accepted") if method == "acceptAll" else (expected,)
                    getattr(self.store, operation).assert_called_once_with(*args)
                    self.store.run_payload.assert_not_called()
                    self.store.set_file_status.assert_not_called()
                    self.store.reject_file.assert_not_called()
                    self.assertNotIn("project", self.bridge._pending_counts)
                    self.assertEqual(self.store in self.bridge._preview_files, method == "acceptAll")
                    self.changed.assert_called_once_with()
                    self.owner.publish.assert_called_once_with()

    def test_busy_slots_do_nothing_and_errors_keep_existing_notice_and_publish_protocol(self):
        self.owner.busy_id = "request"
        self.bridge.acceptAll()
        self.bridge.rejectAll()
        self.bridge.project.assert_not_called()
        self.changed.assert_not_called()
        self.owner.publish.assert_not_called()
        self.owner.busy_id = None
        for method, operation in (("acceptAll", "set_all_status"), ("rejectAll", "reject_all_files")):
            with self.subTest(method=method):
                getattr(self.store, operation).side_effect = OSError("injected batch failure")
                self.changed.reset_mock()
                self.owner.publish.reset_mock()
                getattr(self.bridge, method)()
                self.assertEqual(self.bridge.notices["project"], "injected batch failure")
                self.changed.assert_called_once_with()
                self.owner.publish.assert_called_once_with()

    def test_request_git_diff_deduplicates_in_flight_work(self):
        runner = Mock()
        with patch.object(bridge_module.QThreadPool, "globalInstance", return_value=runner):
            self.store.git_working_tree_diff.return_value = {"ok": True, "files": []}
            self.bridge.requestGitDiff()
            self.bridge.requestGitDiff()
        runner.start.assert_called_once()
        self.assertIn("project", self.bridge._git_diff_loading)

    def test_export_paths_are_bounded_and_shutdown_drops_late_callbacks(self):
        paths = [Path(f"export-{index}.docx") for index in range(300)]
        for path in paths:
            self.bridge._record_export_path(path)
        self.assertEqual(len(self.bridge._export_paths), bridge_module.MAX_EXPORT_PATHS)
        self.assertNotIn(paths[0], self.bridge._export_paths)
        self.assertIn(paths[-1], self.bridge._export_paths)

        self.owner.active_project = "other"
        self.bridge.context_changed()
        self.assertEqual(len(self.bridge._export_paths), 0)

        changed = Mock()
        git_ready = Mock()
        export_finished = Mock()
        self.bridge.changed.connect(changed)
        self.bridge.gitDiffReady.connect(git_ready)
        self.bridge.exportFinished.connect(export_finished)
        self.bridge.shutdown()
        self.bridge._preview_ready("project", self.store, ([], False))
        self.bridge._git_diff_ready("project", "{}")
        self.bridge._emit_export("{}")
        changed.assert_not_called()
        git_ready.assert_not_called()
        export_finished.assert_not_called()


if __name__ == "__main__":
    unittest.main()
