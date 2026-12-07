import hashlib
import json
import os
import sqlite3
import subprocess
import unittest
from pathlib import Path
from datetime import datetime, timezone
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from fireflyccw.conversation.store import ConversationStore
from fireflyccw.preferences import PreferencesBridge
from fireflyccw.storage_cache import (
    clean_figures,
    clear_paper_cache,
    delete_figure_item,
    delete_paper_cache_item,
    format_bytes,
    list_figures,
    list_paper_cache,
    prune_paper_cache,
    read_cache_policy,
    referenced_figures,
    resolve_paper_cache_target,
    storage_stats,
)


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src/fireflyccw/conversation/web"


class StorageCacheTests(unittest.TestCase):
    @staticmethod
    def digest(number):
        return f"{number:064x}"

    def paper(self, root, number, *, size=1, project=None, touched=None):
        cache = (root / "writing" / project if project else root) / "paper-cache"
        cache.mkdir(parents=True, exist_ok=True)
        digest = self.digest(number)
        for suffix in (".json", ".pdf"):
            path = cache / f"{digest}{suffix}"
            path.write_bytes(bytes([number % 251]) * size)
            if touched is not None:
                os.utime(path, (touched, touched))
        return cache

    def test_policy_defaults_and_ini_parsing(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(read_cache_policy(root), (True, 500))
            (root / "preferences.ini").write_text(
                "[General]\nAUTO_CLEAN_CACHE=false\nPAPER_CACHE_LIMIT_MB=1024\n",
                encoding="utf-8",
            )
            self.assertEqual(read_cache_policy(root), (False, 1024))
            (root / "preferences.ini").write_text(
                "[General]\nauto_clean_cache=not-bool\npaper_cache_limit_mb=999\n",
                encoding="utf-8",
            )
            self.assertEqual(read_cache_policy(root), (True, 500))

    def test_stats_and_references(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.paper(root, 1, size=3)
            self.paper(root, 2, size=5, project="project")
            figures = root / "figures"
            figures.mkdir()
            referenced = hashlib.md5(b"referenced").hexdigest() + ".png"
            orphan = hashlib.md5(b"orphan").hexdigest() + ".png"
            (figures / referenced).write_bytes(b"1234")
            (figures / orphan).write_bytes(b"123456")
            (figures / "not-a-figure.png").write_bytes(b"ignored")
            store = ConversationStore(root)
            key = store.create("chat")
            store.append(key, "assistant", f"![x](firefly-figure://{referenced})")
            self.assertEqual(referenced_figures(root), {referenced})
            self.assertEqual(
                storage_stats(root),
                {
                    "paper_count": 2,
                    "paper_files": 4,
                    "paper_bytes": 16,
                    "figure_count": 2,
                    "figure_bytes": 10,
                    "orphan_figure_count": 1,
                    "orphan_figure_bytes": 6,
                },
            )
            store.close()

    def test_reference_and_stats_caches_invalidate_on_database_and_figure_changes(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            figures = root / "figures"
            figures.mkdir()
            first = hashlib.md5(b"first").hexdigest() + ".png"
            second = hashlib.md5(b"second").hexdigest() + ".png"
            (figures / first).write_bytes(b"1")
            store = ConversationStore(root)
            key = store.create("chat")
            store.append(key, "assistant", f"firefly-figure://{first}")
            store.close()
            statements = []
            real_connect = sqlite3.connect

            def traced_connect(*args, **kwargs):
                connection = real_connect(*args, **kwargs)
                connection.set_trace_callback(statements.append)
                return connection

            with patch("fireflyccw.storage_cache.sqlite3.connect", side_effect=traced_connect):
                self.assertEqual(referenced_figures(root), {first})
                self.assertEqual(referenced_figures(root), {first})
                self.assertEqual(sum("SELECT content FROM messages" in sql for sql in statements), 1)
                self.assertEqual(storage_stats(root)["figure_count"], 1)
                self.assertEqual(storage_stats(root)["figure_count"], 1)
                self.assertEqual(sum("SELECT content FROM messages" in sql for sql in statements), 1)
                store = ConversationStore(root)
                store.append(key, "assistant", f"firefly-figure://{second}")
                store.close()
                self.assertEqual(referenced_figures(root), {first, second})
                self.assertEqual(sum("SELECT content FROM messages" in sql for sql in statements), 2)
                (figures / second).write_bytes(b"22")
                self.assertEqual(storage_stats(root)["figure_count"], 2)
                (figures / first).unlink()
                self.assertEqual(storage_stats(root)["figure_count"], 1)

    def test_prune_respects_toggle_lru_and_boundaries(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.paper(root, 1, size=4, touched=10)
            self.paper(root, 2, size=4, touched=20)
            files = root / "files"
            files.mkdir()
            (files / "keep.pdf").write_bytes(b"user")
            external = Path(temp).parent / f"{Path(temp).name}-external"
            external.mkdir()
            self.addCleanup(lambda: (external / "keep.pdf").unlink(missing_ok=True) or external.rmdir())
            (external / "keep.pdf").write_bytes(b"external")
            self.assertEqual(prune_paper_cache(root, limit_bytes=1, enabled=False)["deleted_files"], 0)
            result = prune_paper_cache(root, limit_bytes=8, enabled=True)
            self.assertEqual(result["deleted_papers"], 1)
            self.assertFalse((root / "paper-cache" / f"{self.digest(1)}.json").exists())
            self.assertTrue((root / "paper-cache" / f"{self.digest(2)}.pdf").exists())
            self.assertTrue((files / "keep.pdf").exists())
            self.assertTrue((external / "keep.pdf").exists())

    def test_clean_figures_only_matching_and_safe_files(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            figures = root / "figures"
            figures.mkdir()
            keep = hashlib.md5(b"keep").hexdigest() + ".png"
            orphan = hashlib.md5(b"orphan").hexdigest() + ".png"
            (figures / keep).write_bytes(b"keep")
            (figures / orphan).write_bytes(b"orphan")
            (figures / "other.txt").write_bytes(b"keep")
            outside = root / "outside.png"
            outside.write_bytes(b"outside")
            try:
                (figures / "linked.png").symlink_to(outside)
            except (OSError, NotImplementedError):
                pass
            store = ConversationStore(root)
            key = store.create("chat")
            store.append(key, "assistant", f"firefly-figure://{keep}")
            store.close()
            self.assertEqual(clean_figures(root), {"deleted_files": 1, "freed_bytes": 6})
            self.assertTrue((figures / keep).exists())
            self.assertFalse((figures / orphan).exists())
            self.assertEqual(clean_figures(root, unreferenced_only=False)["deleted_files"], 1)
            self.assertTrue((figures / "other.txt").exists())
            self.assertTrue(outside.exists())

    def test_clear_paper_cache_does_not_touch_project_files_or_checkpoints(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.paper(root, 1, size=4)
            (root / "paper-cache" / ".tmp-file.tmp").write_bytes(b"tmp")
            (root / "files").mkdir()
            (root / "files" / "local.pdf").write_bytes(b"local")
            (root / "checkpoints.sqlite").write_bytes(b"db")
            result = clear_paper_cache(root)
            self.assertEqual(result["deleted_papers"], 1)
            self.assertEqual(result["deleted_files"], 3)
            self.assertFalse(list((root / "paper-cache").glob("*")))
            self.assertTrue((root / "files" / "local.pdf").exists())
            self.assertTrue((root / "checkpoints.sqlite").exists())

    def test_store_delete_auto_cleans_only_when_enabled(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            figures = root / "figures"
            figures.mkdir()
            orphan = hashlib.md5(b"orphan").hexdigest() + ".png"
            (figures / orphan).write_bytes(b"x")
            store = ConversationStore(root)
            key = store.create("chat")
            store.delete(key)
            self.assertFalse((figures / orphan).exists())
            (figures / orphan).write_bytes(b"x")
            (root / "preferences.ini").write_text("[General]\nauto_clean_cache=false\n", encoding="utf-8")
            key = store.create("chat")
            store.delete(key)
            self.assertTrue((figures / orphan).exists())
            store.close()

    def test_preferences_slots_and_immediate_pruning(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        with TemporaryDirectory() as temp:
            root = Path(temp)
            bridge = PreferencesBridge(None, root=root)
            with patch("fireflyccw.preferences.prune_paper_cache") as prune, patch(
                "fireflyccw.preferences.clean_figures"
            ) as clean:
                self.assertTrue(json.loads(bridge.setAutoCleanCache(True))["ok"])
                prune.assert_called_once()
                clean.assert_called_once()
                prune.reset_mock()
                self.assertTrue(json.loads(bridge.setValue("paper_cache_limit_mb", "200"))["ok"])
                prune.assert_called_once()
            self.assertEqual(json.loads(bridge.clearPaperCache())["ok"], True)
            self.assertEqual(json.loads(bridge.clearFigures(True))["ok"], True)
            self.assertEqual(json.loads(bridge.clearFigures(False))["ok"], True)
        self.assertIsNotNone(app)

    def test_format_bytes_and_ui_contract(self):
        self.assertEqual(format_bytes(0), "0 B")
        self.assertEqual(format_bytes(12 * 1024 + 300), "12.3 KB")
        self.assertEqual(format_bytes(45 * 1024 * 1024), "45.0 MB")
        self.assertEqual(format_bytes(1_200 * 1024 * 1024), "1.17 GB")
        html = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        css = (WEB / "style.css").read_text(encoding="utf-8")
        for marker in (
            'id="storage-auto-clean"',
            'id="storage-cache-limit"',
            'id="clear-paper-cache"',
            'id="clear-orphan-figures"',
            'id="clear-all-figures"',
        ):
            self.assertIn(marker, html)
        self.assertIn("preferencesBridge.clearFigures", js)
        self.assertIn(".storage-card", css)
        subprocess.run(["node", "--check", str(WEB / "app.js")], check=True, capture_output=True)

    def test_list_delete_and_resolve_cache_items(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            cache = self.paper(root, 7, size=3)
            digest = self.digest(7)
            (cache / f"{digest}.json").write_text(json.dumps({
                "canonical_id": "doi:10.3390/example",
                "source_label": "OA",
                "source_url": "https://example.test/paper",
                "format": "html",
                "pages": ["one", "two"],
                "fetched_at": "2026-12-02T00:00:00+00:00",
            }), encoding="utf-8")
            store = ConversationStore(root)
            project = store.create_project(name="项目甲")
            project_cache = self.paper(root, 8, project=project["id"], size=2)
            (project_cache / f"{self.digest(8)}.json").write_text(
                json.dumps({"canonical_id": "arxiv:1706.03762", "pages": ["one"]}),
                encoding="utf-8",
            )
            store.close()
            for path in cache.iterdir():
                os.utime(path, (100, 100))
            for path in project_cache.iterdir():
                os.utime(path, (200, 200))
            items = list_paper_cache(root)
            self.assertEqual([item["digest"] for item in items], [self.digest(8), digest])
            self.assertEqual({item["canonical_id"] for item in items}, {"doi:10.3390/example", "arxiv:1706.03762"})
            project_item = next(item for item in items if item["project_id"] == project["id"])
            self.assertEqual(project_item["project_name"], "项目甲")
            global_item = items[1]
            self.assertEqual(global_item["project_name"], "全局缓存")
            self.assertEqual(global_item["page_count"], 2)
            self.assertEqual(global_item["source_label"], "OA")
            self.assertEqual(global_item["source_url"], "https://example.test/paper")
            self.assertEqual(global_item["format"], "html")
            self.assertEqual(global_item["fetched_at"], "2026-12-02T00:00:00+00:00")
            self.assertEqual(global_item["bytes"], sum(path.stat().st_size for path in cache.iterdir()))
            self.assertEqual(global_item["size_text"], format_bytes(global_item["bytes"]))
            self.assertEqual(global_item["updated_at"], datetime.fromtimestamp(100, timezone.utc).isoformat())
            self.assertTrue(global_item["has_json"] and global_item["has_pdf"])
            self.assertEqual(resolve_paper_cache_target(root, "", digest), cache / f"{digest}.pdf")
            self.assertIsNone(resolve_paper_cache_target(root, "../outside", digest))
            self.assertIsNone(resolve_paper_cache_target(root, "", "g" * 64))
            with self.assertRaises(ValueError):
                delete_paper_cache_item(root, "../outside", digest)
            with self.assertRaises(ValueError):
                delete_paper_cache_item(root, "", "G" * 64)
            self.assertEqual(delete_paper_cache_item(root, "", digest),
                             {"deleted_files": 2, "freed_bytes": global_item["bytes"]})
            self.assertIsNone(resolve_paper_cache_target(root, "", digest))
            self.assertEqual(delete_paper_cache_item(root, "", digest)["deleted_files"], 0)
            self.assertEqual(len(list_paper_cache(root)), 1)
            self.assertEqual(delete_paper_cache_item(root, project["id"], self.digest(8))["deleted_files"], 2)

    def test_metadata_fallbacks_and_text_only_targets(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(list_paper_cache(root), [])
            self.assertFalse((root / "conversations.sqlite").exists())
            cache = root / "writing" / "missing-project" / "paper-cache"
            cache.mkdir(parents=True)
            metadata = cache / f"{self.digest(1)}.json"
            for raw in (b"broken", b"\xff", b"[]", b"null",
                        b'{"pages": "text", "canonical_id": [], "source_url": 7}'):
                with self.subTest(raw=raw):
                    metadata.write_bytes(raw)
                    item = list_paper_cache(root)[0]
                    self.assertEqual(item["canonical_id"], self.digest(1)[:12])
                    self.assertEqual(item["project_name"], "missing-project")
                    self.assertEqual(item["page_count"], 0)
                    self.assertEqual(item["source_url"], "")
                    self.assertTrue(item["has_json"])
                    self.assertFalse(item["has_pdf"])
                    self.assertEqual(resolve_paper_cache_target(root, "missing-project", self.digest(1)), cache)
            sqlite3.connect(root / "conversations.sqlite").close()
            self.assertEqual(list_paper_cache(root)[0]["project_name"], "missing-project")
            (root / "conversations.sqlite").write_bytes(b"corrupt")
            self.assertEqual(list_paper_cache(root)[0]["project_name"], "missing-project")

    def test_single_item_validation_and_boundaries(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            cache = self.paper(root, 1, size=4)
            untouched = []
            for parent in (root, root / "files", root / "workspace", cache):
                parent.mkdir(exist_ok=True)
                for name in ("conversations.sqlite", "checkpoints.sqlite", "model-settings.json", "user.pdf"):
                    path = parent / name
                    path.write_bytes(b"keep")
                    untouched.append(path)
            for project in ("..", ".", "../files", "a/b", "a\\b", "a.b", "UPPER", "-a", "a" * 65, None):
                with self.subTest(project=project):
                    with self.assertRaises(ValueError):
                        delete_paper_cache_item(root, project, self.digest(1))
                    self.assertIsNone(resolve_paper_cache_target(root, project, self.digest(1)))
            for digest in ("", "a" * 63, "a" * 65, "A" * 64, "../" + self.digest(1),
                           self.digest(1) + ".pdf", self.digest(1) + "\n", None):
                with self.subTest(digest=digest):
                    with self.assertRaises(ValueError):
                        delete_paper_cache_item(root, "", digest)
                    self.assertIsNone(resolve_paper_cache_target(root, "", digest))
            self.assertEqual(delete_paper_cache_item(root, "", self.digest(1))["deleted_files"], 2)
            self.assertTrue(all(path.read_bytes() == b"keep" for path in untouched))
            for figure in ("../a.png", "A" * 32 + ".png", "a" * 31 + ".png",
                           "a" * 32 + ".png\n", "a" * 32 + ".jpg", None):
                with self.subTest(figure=figure), self.assertRaises(ValueError):
                    delete_figure_item(root, figure)

    def test_single_item_operations_ignore_file_symlinks(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            outside = root / "workspace"
            outside.mkdir()
            target = outside / "user.pdf"
            target.write_bytes(b"private")
            cache = root / "paper-cache"
            cache.mkdir()
            figures = root / "figures"
            figures.mkdir()
            try:
                (cache / f"{self.digest(1)}.pdf").symlink_to(target)
            except OSError as error:
                self.skipTest(f"File symlinks unavailable: {error}")
            (cache / f"{self.digest(1)}.json").symlink_to(target)
            figure = "a" * 32 + ".png"
            (figures / figure).symlink_to(target)
            self.assertEqual(list_paper_cache(root), [])
            self.assertEqual(list_figures(root), [])
            self.assertIsNone(resolve_paper_cache_target(root, "", self.digest(1)))
            self.assertEqual(delete_paper_cache_item(root, "", self.digest(1))["deleted_files"], 0)
            self.assertEqual(delete_figure_item(root, figure)["deleted_files"], 0)
            self.assertEqual(target.read_bytes(), b"private")

    def test_directory_links_are_not_listed_opened_or_deleted(self):
        with TemporaryDirectory() as temp, TemporaryDirectory() as external:
            root, outside = Path(temp), Path(external)
            digest, figure = self.digest(1), "a" * 32 + ".png"
            (outside / f"{digest}.pdf").write_bytes(b"private")
            (outside / figure).write_bytes(b"private")
            (outside / "paper-cache").mkdir()
            (outside / "paper-cache" / f"{digest}.pdf").write_bytes(b"private")
            (root / "writing").mkdir()
            links = [root / "paper-cache", root / "figures", root / "writing" / "linked"]
            for link in links:
                if os.name == "nt":
                    result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                                            capture_output=True)
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    link.symlink_to(outside, target_is_directory=True)
            try:
                self.assertEqual(list_paper_cache(root), [])
                self.assertEqual(list_figures(root), [])
                for project in ("", "linked"):
                    self.assertIsNone(resolve_paper_cache_target(root, project, digest))
                    self.assertEqual(delete_paper_cache_item(root, project, digest)["deleted_files"], 0)
                self.assertEqual(delete_figure_item(root, figure)["deleted_files"], 0)
                bridge = PreferencesBridge(None, root=root)
                with patch("fireflyccw.preferences.QDesktopServices.openUrl", return_value=True) as opened:
                    bridge.openFiguresFolder()
                    self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), root)
                    bridge.openPaperCacheFolder()
                    self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), root / "writing")
                    opened.reset_mock()
                    self.assertFalse(json.loads(bridge.openPaperCacheItem("", digest))["ok"])
                    opened.assert_not_called()
                self.assertEqual((outside / f"{digest}.pdf").read_bytes(), b"private")
                self.assertEqual((outside / figure).read_bytes(), b"private")
            finally:
                # Remove only the links, never recursively traverse the external target.
                for link in links:
                    if os.name == "nt":
                        link.rmdir()
                    else:
                        link.unlink()

    def test_list_and_delete_figure_items(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            figures = root / "figures"
            figures.mkdir()
            first = hashlib.md5(b"first").hexdigest() + ".png"
            second = hashlib.md5(b"second").hexdigest() + ".png"
            (figures / first).write_bytes(b"1")
            (figures / second).write_bytes(b"22")
            (figures / "other.png").write_bytes(b"ignored")
            (figures / ("f" * 32 + ".png")).mkdir()
            os.utime(figures / first, (100, 100))
            os.utime(figures / second, (200, 200))
            items = list_figures(root)
            self.assertEqual([item["figure_id"] for item in items], [second, first])
            self.assertEqual({item["figure_id"] for item in items}, {first, second})
            self.assertTrue(all(item["referenced"] is False for item in items))
            store = ConversationStore(root)
            try:
                key = store.create("chat")
                store.append(key, "assistant", f"firefly-figure://{first}")
                self.assertEqual([item["referenced"] for item in list_figures(root)], [False, True])
            finally:
                store.close()
            (root / "conversations.sqlite").write_bytes(b"corrupt")
            self.assertTrue(all(item["referenced"] is None for item in list_figures(root)))
            self.assertEqual(items[0]["bytes"], 2)
            self.assertEqual(items[0]["size_text"], "2 B")
            self.assertEqual(items[0]["updated_at"], datetime.fromtimestamp(200, timezone.utc).isoformat())
            self.assertEqual(delete_figure_item(root, first), {"deleted_files": 1, "freed_bytes": 1})
            self.assertFalse((figures / first).exists())
            self.assertEqual(delete_figure_item(root, first), {"deleted_files": 0, "freed_bytes": 0})
            with self.assertRaises(ValueError):
                delete_figure_item(root, "../" + second)

    def test_preferences_inspection_slots(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        with TemporaryDirectory() as temp:
            root = Path(temp)
            self.paper(root, 1, size=2)
            figure = hashlib.md5(b"figure").hexdigest() + ".png"
            (root / "figures").mkdir()
            (root / "figures" / figure).write_bytes(b"png")
            bridge = PreferencesBridge(None, root=root)
            papers = json.loads(bridge.listPaperCache())
            figures = json.loads(bridge.listFigures())
            self.assertTrue(papers["ok"])
            self.assertEqual(len(papers["items"]), 1)
            self.assertTrue(figures["ok"])
            self.assertEqual(figures["items"][0]["figure_id"], figure)
            with patch("fireflyccw.preferences.QDesktopServices.openUrl", return_value=True) as opened:
                self.assertTrue(json.loads(bridge.openPaperCacheFolder())["ok"])
                self.assertTrue(json.loads(bridge.openFiguresFolder())["ok"])
                self.assertEqual(opened.call_count, 2)
            self.assertTrue(json.loads(bridge.deleteFigureItem(figure))["ok"])
            self.assertTrue(json.loads(bridge.deletePaperCacheItem("", self.digest(1)))["ok"])
        self.assertIsNotNone(app)

    def test_inspection_ui_contract(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        js = (WEB / "app.js").read_text(encoding="utf-8")
        css = (WEB / "style.css").read_text(encoding="utf-8")
        for marker in (
            'id="toggle-paper-cache-list"',
            'id="open-paper-cache-folder"',
            'id="storage-paper-list"',
            'id="toggle-figure-cache-list"',
            'id="open-figures-folder"',
            'id="storage-figure-list"',
        ):
            self.assertIn(marker, html)
        for marker in ("listPaperCache", "openPaperCacheItem", "deleteFigureItem", "fireflyHydrateFigures"):
            self.assertIn(marker, js)
        for marker in (".storage-item-list", ".storage-item", ".storage-figure-grid", ".storage-figure-card"):
            self.assertIn(marker, css)


if __name__ == "__main__":
    unittest.main()
