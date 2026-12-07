"""On-disk review regressions, isolated from the user's application data."""

import shutil
import os
import unittest
import zipfile
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.sax.saxutils import escape

from fireflyccw.review.documents import MAX_DOCX_ENTRIES, MAX_DOCX_XML_BYTES, decode, extract_docx_text, parse_pdf
from fireflyccw.review.store import ReviewStore


def docx_bytes(paragraphs, *, bold=False):
    """Small valid OPC Word package, without optional authoring dependencies."""
    body = "".join(
        "<w:p><w:r>" + ("<w:rPr><w:b/></w:rPr>" if bold else "")
        + f"<w:t>{escape(text)}</w:t></w:r></w:p>"
        for text in paragraphs
    )
    output = BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>'
        ))
        archive.writestr("_rels/.rels", (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>'
        ))
        archive.writestr("word/document.xml", (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}<w:sectPr/></w:body></w:document>"
        ))
    return output.getvalue()


def pdf_bytes(text="PDF remains previewable."):
    payload = text.encode("ascii")
    content = b"BT /F1 14 Tf 40 700 Td (" + payload + b") Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(b"xref\n0 6\n0000000000 65535 f \n")
    output.extend(b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets[1:]))
    output.extend(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n")
    return bytes(output)


OFFICE_AVAILABLE = bool(
    shutil.which("officecli")
    or (Path.home() / "AppData/Local/OfficeCLI/officecli.exe").is_file()
)


class ReviewStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="firefly-review-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = ReviewStore(self.root, "review-test")

    def write(self, relative, data):
        target = self.store.files_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def changed_text(self, before, after, *, encoding="utf-8", name="paper.txt"):
        target = self.write(name, before.encode(encoding))
        run = self.store.begin_run("测试变更")
        target.write_bytes(after.encode(encoding))
        payload = self.store.scan_run(run)
        return target, run, payload

    def test_large_pdfs_are_previewable_but_never_read_or_snapshotted(self):
        for index in range(8):
            target = self.store.files_root / f"paper-{index}.pdf"
            with target.open("wb") as stream:
                stream.truncate(8 * 1024 * 1024)
        with patch.object(Path, "open", side_effect=AssertionError("must not read PDF content")), \
                patch.object(Path, "read_bytes", side_effect=AssertionError("must not read PDF content")):
            run = self.store.begin_run()
            self.assertEqual(self.store.scan_run(run)["change_count"], 0)
            payload = self.store.payload()
            self.assertEqual(len(payload["files"]), 8)
            self.assertTrue(all(item["size"] == 8 * 1024 * 1024 for item in payload["files"]))
            self.assertTrue(all(item["supported"] for item in self.store.list_tree()))
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM review_files").fetchone()[0], 0)
        self.assertLess(self.store.path.stat().st_size, 100 * 1024)
        self.write("editable.md", b"also metadata only")
        with patch.object(Path, "open", side_effect=AssertionError("payload reads content")), \
                patch.object(Path, "read_bytes", side_effect=AssertionError("payload reads content")):
            self.assertEqual(len(self.store.payload()["files"]), 9)

    def test_pdf_preview_still_extracts_real_text(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        target = self.store.files_root / "preview.pdf"
        target.write_bytes(pdf_bytes())
        self.assertIn("PDF remains previewable.", self.store.read_file_preview("preview.pdf")["content"])
        self.assertTrue(next(item for item in self.store.list_tree() if item["path"] == "preview.pdf")["supported"])
        self.assertEqual(self.store.current_files(), {})
        app.processEvents()

    def test_parse_pdf_rejects_invalid_header_and_empty_pdf(self):
        with self.assertRaisesRegex(ValueError, "PDF"):
            parse_pdf(b"not a pdf")
        with self.assertRaisesRegex(ValueError, "PDF"):
            parse_pdf(b"%PDF-1.4\n%%EOF")

    def test_extract_docx_text_rejects_zip_bombs(self):
        def archive_bytes(entries, compression=zipfile.ZIP_STORED):
            output = BytesIO()
            with zipfile.ZipFile(output, "w", compression) as archive:
                for name, data in entries:
                    archive.writestr(name, data)
            return output.getvalue()

        with self.subTest(kind="entry count"):
            entries = [("word/document.xml", b"<w:document/>")]
            entries.extend((f"extra/{i}", b"x") for i in range(MAX_DOCX_ENTRIES))
            with self.assertRaises(ValueError):
                extract_docx_text(archive_bytes(entries), allow_empty=True)

        with self.subTest(kind="document xml size"):
            entries = [("word/document.xml", b"x" * (MAX_DOCX_XML_BYTES + 1))]
            with self.assertRaises(ValueError):
                extract_docx_text(archive_bytes(entries), allow_empty=True)

        with self.subTest(kind="compression ratio"):
            entries = [
                ("word/document.xml", b"<w:document/>"),
                ("word/media/blob.bin", b"\0" * (1024 * 1024 + 1)),
            ]
            with self.assertRaises(ValueError):
                extract_docx_text(archive_bytes(entries, zipfile.ZIP_DEFLATED), allow_empty=True)

    def test_incremental_scan_reads_only_changed_files_and_single_baseline_blob(self):
        target = self.write("paper.md", b"before")
        self.write("untouched.txt", b"stable")
        run = self.store.begin_run()
        queries = []
        connect = self.store.connect

        @contextmanager
        def traced_connect():
            with connect() as db:
                db.set_trace_callback(queries.append)
                yield db

        with patch.object(self.store, "connect", traced_connect):
            with patch.object(Path, "open", side_effect=AssertionError("unchanged file read")):
                self.assertEqual(self.store.scan_run(run)["change_count"], 0)
            self.assertFalse(any("before_data" in query or "after_data" in query for query in queries))
            stamp = target.stat()
            os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 1_000_000))
            self.assertEqual(self.store.scan_run(run)["change_count"], 0)
            self.assertFalse(any("before_data" in query or "after_data" in query for query in queries))
            target.write_bytes(b"after, changed")
            with patch.object(Path, "open", autospec=True, side_effect=Path.open) as reads:
                self.assertEqual(self.store.scan_run(run)["change_count"], 1)
                self.assertEqual([call.args[0] for call in reads.call_args_list], [target])
            selects = [query for query in queries if query.startswith("SELECT")]
            self.assertFalse(any("SELECT * FROM review_files" in query for query in selects))
            blobs = [query for query in selects if "before_data" in query or "after_data" in query]
            self.assertEqual(len(blobs), 1)
            self.assertIn("SELECT before_data", blobs[0])
            queries.clear()
            with patch.object(Path, "open", side_effect=AssertionError("unchanged edited file read")):
                self.assertEqual(self.store.scan_run(run)["change_count"], 1)
                self.store.payload(run)
            self.assertFalse(any("before_data" in query or "after_data" in query for query in queries))
        target.unlink()
        self.assertEqual(self.store.scan_run(run)["changes"][0]["kind"], "deleted")
        target.write_bytes(b"before")
        self.assertEqual(self.store.scan_run(run)["change_count"], 0)

    def test_snapshot_limits_skip_excess_files_without_blocking_changes(self):
        first = self.write("first.md", b"1234")
        self.write("second.md", b"123456")
        for constant, limit in (("MAX_SNAPSHOT_TOTAL_BYTES", 8), ("MAX_SNAPSHOT_FILES", 1), ("MAX_FILE_BYTES", 5)):
            with self.subTest(constant=constant):
                first.write_bytes(b"1234")
                with patch("fireflyccw.review.store." + constant, limit):
                    run = self.store.begin_run()
                    self.assertTrue(self.store.snapshot_truncated)
                    with self.store.connect() as db:
                        self.assertEqual([r["path"] for r in db.execute(
                            "SELECT path FROM review_files WHERE run_id=?", (run,))], ["first.md"])
                    first.write_bytes(b"abcd")
                    changes = self.store.scan_run(run)["changes"]
                    self.assertEqual([(c["path"], c["kind"]) for c in changes], [("first.md", "modified")])
                    self.assertTrue(self.store.snapshot_truncated)
                    self.assertTrue(self.store.last_scan_changed)
                    self.store.scan_run(run)
                    self.assertFalse(self.store.last_scan_changed)
        run = self.store.begin_run()
        self.assertFalse(self.store.snapshot_truncated)
        with patch("fireflyccw.review.store.MAX_SNAPSHOT_TOTAL_BYTES", 8):
            self.assertEqual(self.store.scan_run(run)["change_count"], 0)
            self.assertTrue(self.store.snapshot_truncated)
        first.write_bytes(b"x" * 20)
        with patch("fireflyccw.review.store.MAX_FILE_BYTES", 10):
            self.assertEqual(self.store.scan_run(run)["change_count"], 0)
        first.unlink()
        self.assertEqual(self.store.scan_run(run)["changes"][0]["kind"], "deleted")

    def test_growth_during_snapshot_and_scan_is_skipped_and_not_cached(self):
        first = self.write("a.md", b"1234")
        large = self.write("b.md", b"5678")
        later = self.write("c.md", b"abcd")
        real_open = Path.open

        def growing_open(path, *args, **kwargs):
            if path == large and args == ("rb",):
                return BytesIO(b"x" * 40)
            return real_open(path, *args, **kwargs)

        for constant, limit in (("MAX_FILE_BYTES", 10), ("MAX_SNAPSHOT_TOTAL_BYTES", 12)):
            with self.subTest(constant=constant):
                with patch("fireflyccw.review.store." + constant, limit), \
                        patch.object(Path, "open", autospec=True, side_effect=growing_open):
                    run = self.store.begin_run()
                    self.assertTrue(self.store.snapshot_truncated)
                    with self.store.connect() as db:
                        self.assertEqual([r["path"] for r in db.execute(
                            "SELECT path FROM review_files WHERE run_id=? ORDER BY path", (run,))], ["a.md", "c.md"])
                run = self.store.begin_run()
                first.write_bytes(b"4321")
                large.write_bytes(b"8765")
                later.write_bytes(b"dcba")
                with patch("fireflyccw.review.store." + constant, limit), \
                        patch.object(Path, "open", autospec=True, side_effect=growing_open):
                    changes = self.store.scan_run(run)["changes"]
                    self.assertEqual([c["path"] for c in changes], ["a.md", "c.md"])
                    self.assertTrue(self.store.snapshot_truncated)
                self.assertEqual(self.store.scan_run(run)["change_count"], 3)
                first.write_bytes(b"1234")
                large.write_bytes(b"5678")
                later.write_bytes(b"abcd")

    def test_new_files_respect_run_file_limit_without_losing_deletions(self):
        first = self.write("first.md", b"first")
        with patch("fireflyccw.review.store.MAX_SNAPSHOT_FILES", 1):
            run = self.store.begin_run()
            first.unlink()
            self.write("new.md", b"new")
            changes = self.store.scan_run(run)["changes"]
            self.assertEqual([(c["path"], c["kind"]) for c in changes], [("first.md", "deleted")])
            self.assertTrue(self.store.snapshot_truncated)
            with self.store.connect() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM review_files WHERE run_id=?", (run,)).fetchone()[0], 1)

    def test_truncated_baseline_does_not_misclassify_skipped_existing_files_as_added(self):
        tracked = self.write("first.md", b"small")
        skipped = self.write("second.md", b"x" * 20)
        with patch("fireflyccw.review.store.MAX_FILE_BYTES", 10):
            run = self.store.begin_run()
        skipped.write_bytes(b"now small")
        tracked.write_bytes(b"edited")
        restored = ReviewStore(self.root, "review-test")
        changes = restored.scan_run(run)["changes"]
        self.assertEqual([(c["path"], c["kind"]) for c in changes], [("first.md", "modified")])
        self.assertTrue(restored.snapshot_truncated)
        with self.assertRaises(ValueError):
            restored.reject_file(run, "second.md")
        self.assertEqual(skipped.read_bytes(), b"now small")

    def test_payload_caps_enumeration_and_index_is_installed_on_existing_store(self):
        with self.store.connect() as db:
            db.execute("DROP INDEX review_files_run_change")
        store = ReviewStore(self.root, "review-test")
        with store.connect() as db:
            self.assertEqual([r["name"] for r in db.execute("PRAGMA index_info(review_files_run_change)")],
                             ["run_id", "change_type", "path"])
            plan = db.execute("EXPLAIN QUERY PLAN SELECT path,change_type,diff_json FROM review_files "
                              "INDEXED BY review_files_run_change WHERE run_id=? AND change_type!='unchanged'",
                              ("test",)).fetchall()
            self.assertTrue(any("review_files_run_change" in row["detail"] for row in plan))

        def entries():
            for index in range(4):
                yield str(index), Path(f"{index}.pdf"), 123, 0
            raise AssertionError("payload traversed past its limit")

        with patch("fireflyccw.review.store.MAX_TREE_ENTRIES", 3), \
                patch.object(store, "_iter_file_entries", side_effect=entries):
            payload = store.payload()
            self.assertEqual(len(payload["files"]), 3)
            self.assertTrue(payload["files_truncated"])
        self.assertFalse(store.payload()["files_truncated"])

    def test_tree_reports_truncation_without_reading_file_contents(self):
        for index in range(4):
            self.write(f"file-{index}.pdf", b"metadata")
        with patch("fireflyccw.review.store.MAX_TREE_ENTRIES", 3), \
                patch.object(Path, "read_bytes", side_effect=AssertionError("tree reads content")):
            self.assertEqual(len(self.store.list_tree()), 3)
            self.assertTrue(self.store.tree_truncated)
        self.assertEqual(len(self.store.list_tree()), 4)
        self.assertFalse(self.store.tree_truncated)

    def test_diff_context_dual_line_numbers_word_segments_and_counts(self):
        before = "标题\n前文一\n前文二\nThe cat sleeps.\n保留行\n删除行\n末尾\n"
        after = "标题\n前文一\n前文二\nThe dog sleeps.\n保留行\n末尾\n新增一\n新增二\n"
        _, run, payload = self.changed_text(before, after)
        self.assertEqual(payload["change_count"], 1)
        self.assertEqual(payload["pending_files"], 1)
        self.assertEqual(payload["pending_hunks"], 3)
        self.assertEqual(payload["added_lines"], 3)
        self.assertEqual(payload["deleted_lines"], 2)
        change = payload["changes"][0]
        self.assertEqual(change["kind"], "modified")
        self.assertEqual(change["status"], "pending")
        self.assertEqual(change["before_text"], before)
        self.assertEqual(change["after_text"], after)
        modified, deleted, added = change["hunks"]
        self.assertEqual(
            [(h["before_start"], h["before_end"], h["after_start"], h["after_end"])
             for h in change["hunks"]],
            [(4, 4, 4, 4), (6, 6, 6, 5), (8, 7, 7, 8)],
        )
        self.assertEqual(modified["before_context"], ["标题", "前文一", "前文二"])
        self.assertEqual(modified["after_context"], ["标题", "前文一", "前文二"])
        self.assertEqual(modified["segments"], [{"kind": "replace", "before": "cat", "after": "dog"}])
        self.assertEqual([h["kind"] for h in (modified, deleted, added)], ["modified", "deleted", "added"])
        for hunk in change["hunks"]:
            self.assertEqual(hunk["status"], "pending")
            self.assertTrue(hunk["hunk_rejectable"])
        self.assertEqual(ReviewStore(self.root, "review-test").run_payload(run), payload)

    def check_hunk_rollback(self, kind):
        for encoding in ("utf-8", "utf-8-sig", "gb18030"):
            for newline in ("\n", "\r\n"):
                with self.subTest(kind=kind, encoding=encoding, newline=repr(newline)):
                    original = ["起始", "旧目标", "间隔甲", "间隔乙", "旧结尾", "收尾"]
                    edited = original.copy()
                    edited[4] = "新结尾"
                    if kind == "modified":
                        edited[1] = "新目标"
                    elif kind == "added":
                        edited.insert(1, "新增目标")
                    else:
                        del edited[1]
                    before = newline.join(original) + newline
                    after = newline.join(edited) + newline
                    name = f"{kind}-{encoding}-{len(newline)}.txt"
                    target, run, initial = self.changed_text(before, after, encoding=encoding, name=name)
                    change = next(c for c in initial["changes"] if c["path"] == name)
                    self.assertEqual(len(change["hunks"]), 2)
                    self.assertEqual(change["hunks"][0]["kind"], kind)
                    remaining = self.store.reject_hunk(run, name, 0)
                    expected = original.copy()
                    expected[4] = "新结尾"
                    expected_bytes = (newline.join(expected) + newline).encode(encoding)
                    self.assertEqual(
                        target.read_bytes(), expected_bytes,
                        f"实际回滚文本：{target.read_bytes().decode(encoding)!r}",
                    )
                    self.assertEqual(decode(target.read_bytes())[1], encoding)
                    change = next(c for c in remaining["changes"] if c["path"] == name)
                    self.assertEqual(len(change["hunks"]), 1)
                    hunk = change["hunks"][0]
                    self.assertEqual((hunk["before"], hunk["after"]), ("旧结尾", "新结尾"))
                    self.assertEqual((hunk["before_start"], hunk["after_start"]), (5, 5))
                    self.assertEqual(remaining["added_lines"], 1)
                    self.assertEqual(remaining["deleted_lines"], 1)
                    self.assertEqual(remaining["pending_hunks"], 1)
                    self.assertEqual(self.store.scan_run(run), remaining)

    def test_reject_modified_hunk_preserves_other_hunks_encoding_and_line_endings(self):
        self.check_hunk_rollback("modified")

    def test_reject_added_hunk_preserves_other_hunks_encoding_and_line_endings(self):
        self.check_hunk_rollback("added")

    def test_reject_deleted_hunk_preserves_other_hunks_encoding_and_line_endings(self):
        self.check_hunk_rollback("deleted")

    def test_reject_last_hunk_restores_original_final_newline(self):
        for ending in ("", "\n", "\r\n"):
            with self.subTest(ending=repr(ending)):
                before = "开头\n旧末行" + ending
                after = "开头\n新末行" + ending
                target, run, _ = self.changed_text(before, after, name=f"ending-{len(ending)}.txt")
                payload = self.store.reject_hunk(run, target.name, 0)
                self.assertEqual(target.read_bytes(), before.encode("utf-8"))
                self.assertEqual(payload["changes"], [])
                self.assertEqual(payload["pending_hunks"], 0)

    def test_reject_file_modified_added_deleted_restores_exact_disk_state(self):
        original = "修改前\r\n第二行\r\n".encode("utf-8-sig")
        deleted_bytes = "删除前的中文快照。\n".encode("gb18030")
        modified = self.write("modified.txt", original)
        deleted = self.write("nested/deleted.txt", deleted_bytes)
        run = self.store.begin_run()
        modified.write_bytes("修改后".encode("utf-8"))
        added = self.write("added.txt", b"new file\n")
        deleted.unlink()
        deleted.parent.rmdir()
        payload = self.store.scan_run(run)
        self.assertEqual(
            {c["path"]: c["kind"] for c in payload["changes"]},
            {"modified.txt": "modified", "added.txt": "added", "nested/deleted.txt": "deleted"},
        )
        payload = self.store.reject_file(run, "modified.txt")
        self.assertEqual(modified.read_bytes(), original)
        self.assertEqual(payload["change_count"], 2)
        payload = self.store.reject_file(run, "added.txt")
        self.assertFalse(added.exists())
        self.assertEqual(payload["change_count"], 1)
        payload = self.store.reject_file(run, "nested/deleted.txt")
        self.assertEqual(deleted.read_bytes(), deleted_bytes)
        self.assertEqual(payload["changes"], [])
        for key in ("change_count", "added_lines", "deleted_lines", "pending_files", "pending_hunks"):
            self.assertEqual(payload[key], 0)
        self.assertFalse(list(self.store.files_root.rglob("*.firefly-review-tmp")))

    def test_reject_operations_use_compare_and_swap_against_external_edits(self):
        target, run, _ = self.changed_text("before\n", "after\n", name="file.txt")
        target.write_bytes(b"external\n")
        with self.assertRaises(ValueError):
            self.store.reject_file(run, "file.txt")
        self.assertEqual(target.read_bytes(), b"external\n")

        target, run, _ = self.changed_text("before\n", "after\n", name="hunk.txt")
        target.write_bytes(b"external\n")
        with self.assertRaises(ValueError):
            self.store.reject_hunk(run, "hunk.txt", 0)
        self.assertEqual(target.read_bytes(), b"external\n")

        first = self.write("first.txt", b"before first\n")
        second = self.write("second.txt", b"before second\n")
        run = self.store.begin_run()
        first.write_bytes(b"after first\n")
        second.write_bytes(b"after second\n")
        self.store.scan_run(run)
        second.write_bytes(b"external second\n")
        with self.assertRaises(ValueError):
            self.store.reject_all_files(run)
        self.assertEqual(first.read_bytes(), b"after first\n")
        self.assertEqual(second.read_bytes(), b"external second\n")

    def test_reject_hunk_normalizes_mismatched_line_endings(self):
        for baseline_newline, current_newline in (("\r\n", "\n"), ("\n", "\r\n")):
            with self.subTest(baseline=repr(baseline_newline), current=repr(current_newline)):
                before = baseline_newline.join(("first", "old", "last")) + baseline_newline
                after = current_newline.join(("first", "new", "last")) + current_newline
                target, run, _ = self.changed_text(before, after, name="line-endings.txt")
                self.store.reject_hunk(run, "line-endings.txt", 0)
                restored = target.read_bytes().decode("utf-8")
                self.assertEqual(restored, current_newline.join(("first", "old", "last")) + current_newline)
                if current_newline == "\n":
                    self.assertNotIn("\r\n", restored)
                else:
                    self.assertNotIn("\n", restored.replace("\r\n", ""))

    def test_accept_one_and_all_files_persists_without_reverting_content(self):
        self.write("modified.txt", b"before\n")
        self.write("deleted.txt", b"delete me\n")
        run = self.store.begin_run()
        self.write("modified.txt", b"after\n")
        self.write("added.txt", b"added\n")
        (self.store.files_root / "deleted.txt").unlink()
        self.store.scan_run(run)
        expected_files = self.store.current_files()
        payload = self.store.set_file_status(run, "modified.txt", "accepted")
        self.assertEqual(payload["pending_files"], 2)
        modified = next(c for c in payload["changes"] if c["path"] == "modified.txt")
        self.assertEqual(modified["status"], "accepted")
        self.assertTrue(all(h["status"] == "accepted" for h in modified["hunks"]))
        # ReviewBridge.acceptAll uses this same public store operation per file.
        for change in payload["changes"]:
            self.store.set_file_status(run, change["path"], "accepted")
        payload = self.store.finish_run(run)
        self.assertEqual(payload["status"], "finished")
        self.assertEqual(payload["pending_files"], 0)
        self.assertEqual(payload["pending_hunks"], 0)
        for change in payload["changes"]:
            self.assertEqual(change["status"], "accepted")
            self.assertTrue(all(h["status"] == "accepted" for h in change["hunks"]))
        self.assertEqual(self.store.current_files(), expected_files)
        self.assertEqual(ReviewStore(self.root, "review-test").run_payload(run), payload)

    def test_preview_text_docx_truncation_and_path_confinement(self):
        for encoding in ("utf-8", "utf-8-sig", "gb18030"):
            with self.subTest(encoding=encoding):
                text = "标题\n正文预览"
                self.write("preview.txt", text.encode(encoding))
                self.assertEqual(self.store.read_file_preview("preview.txt"), {
                    "path": "preview.txt", "content": text, "truncated": False,
                })
        self.write("preview.docx", docx_bytes(["段落甲", "段落乙 & <原文>"]))
        self.assertEqual(self.store.read_file_preview("preview.docx"), {
            "path": "preview.docx", "content": "段落甲\n\n段落乙 & <原文>", "truncated": False,
        })
        self.write("long.txt", ("长" * 200001).encode("utf-8"))
        preview = self.store.read_file_preview("long.txt")
        self.assertTrue(preview["truncated"])
        self.assertEqual(len(preview["content"]), 200000)
        outside = self.store.folder / "outside.txt"
        outside.write_text("不可读取", encoding="utf-8")
        for path in ("../outside.txt", "nested/../../outside.txt", str(outside.resolve())):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "路径无效"):
                self.store.read_file_preview(path)
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.store.read_file_preview("missing.txt")

    @unittest.skipUnless(OFFICE_AVAILABLE, "DOCX ReviewStore parsing requires OfficeCLI")
    def test_docx_hunks_cannot_be_rejected_but_whole_file_is_restored(self):
        before = docx_bytes(["原文第一段", "保留第二段"])
        after = docx_bytes(["修改第一段", "保留第二段"], bold=True)
        target = self.write("paper.docx", before)
        run = self.store.begin_run()
        target.write_bytes(after)
        change = self.store.scan_run(run)["changes"][0]
        self.assertEqual(change["kind"], "modified")
        self.assertTrue(change["hunks"])
        self.assertTrue(change["format_changes"])
        for index, hunk in enumerate(change["hunks"]):
            self.assertFalse(hunk["hunk_rejectable"])
            with self.assertRaisesRegex(ValueError, "DOCX.*整份恢复"):
                self.store.reject_hunk(run, "paper.docx", index)
            self.assertEqual(target.read_bytes(), after)
        payload = self.store.reject_file(run, "paper.docx")
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(payload["changes"], [])
        self.assertEqual(self.store.read_file_preview("paper.docx")["content"], "原文第一段\n\n保留第二段")

    @unittest.skipUnless(OFFICE_AVAILABLE, "DOCX ReviewStore parsing requires OfficeCLI")
    def test_docx_format_only_change_is_pending_until_accepted(self):
        target = self.write("format.docx", docx_bytes(["文字未修改"]))
        run = self.store.begin_run()
        target.write_bytes(docx_bytes(["文字未修改"], bold=True))
        payload = self.store.scan_run(run)
        change = payload["changes"][0]
        self.assertEqual(change["status"], "pending")
        self.assertEqual(change["hunks"], [])
        self.assertTrue(change["format_changes"])
        self.assertEqual(payload["pending_files"], 1)
        accepted = self.store.set_file_status(run, "format.docx", "accepted")
        self.assertEqual(accepted["pending_files"], 0)
        self.assertEqual(accepted["changes"][0]["status"], "accepted")


if __name__ == "__main__":
    unittest.main()
