"""Metadata-only project summaries and writing-only agent registration."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fireflyccw.review.store import IGNORED_DIRS
from fireflyccw.runtime import PROMPTS, open_agent
from fireflyccw.smoke import OfflineModel
from fireflyccw.writing.tools import document_tools


class ProjectOverviewTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="firefly-overview-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.tool = next(tool for tool in document_tools(self.root) if tool.name == "project_overview")

    def write(self, path, data=b"x"):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def overview(self, **args):
        return json.loads(self.tool.invoke(args))

    def test_tree_and_full_subtree_aggregates_beyond_display_depth(self):
        self.write("可用文献/a.PDF", b"1234")
        self.write("可用文献/子集/b.pdf", b"12345")
        self.write("可用文献/子集/c.txt", b"123")
        self.write("数据/table.csv", b"12")
        self.write("README.md", b"1")
        result = self.overview()
        self.assertEqual(result["path"], "/")
        self.assertEqual((result["total_files"], result["total_dirs"], result["total_bytes"]), (5, 3, 15))
        self.assertEqual(result["extensions"], {".pdf": 2, ".md": 1, ".csv": 1, ".txt": 1})
        self.assertEqual(next(iter(result["extensions"])), ".pdf")
        self.assertFalse(result["scan_truncated"])
        self.assertFalse(result["entries_truncated"])
        entries = {entry["path"]: entry for entry in result["entries"]}
        self.assertEqual(entries["/可用文献"], {
            "path": "/可用文献", "kind": "dir", "depth": 0, "files": 3, "dirs": 1,
            "bytes": 12, "top_extensions": {".pdf": 2, ".txt": 1},
        })
        self.assertEqual(entries["/可用文献/子集"], {
            "path": "/可用文献/子集", "kind": "dir", "depth": 1, "files": 2, "dirs": 0,
            "bytes": 8, "top_extensions": {".pdf": 1, ".txt": 1},
        })
        self.assertEqual(entries["/可用文献/a.PDF"],
                         {"path": "/可用文献/a.PDF", "kind": "file", "depth": 1, "size": 4})
        self.assertNotIn("/可用文献/子集/b.pdf", entries)
        for path in ("可用文献", "/可用文献/", "/./可用文献//"):
            with self.subTest(path=path):
                subtree = self.overview(path=path)
                self.assertEqual(subtree["path"], "/可用文献")
                self.assertEqual((subtree["total_files"], subtree["total_dirs"], subtree["total_bytes"]),
                                 (3, 1, 12))
                self.assertEqual(subtree["extensions"], {".pdf": 2, ".txt": 1})

    def test_ignored_names_and_zero_content_reads(self):
        for name in IGNORED_DIRS | {".hidden", "SKILLS", "Node_Modules"}:
            self.write(f"{name}/private.txt", b"secret")
            self.write(f"visible/{name}/private.txt", b"secret")
        self.write(".secret")
        self.write("visible/.secret")
        self.write("draft.md.firefly-review-tmp")
        self.write("visible/draft.MD.FIREFLY-REVIEW-TMP")
        self.write("visible/paper.pdf", b"12345")
        self.write("README", b"12")
        with (
            patch.object(Path, "read_bytes", side_effect=AssertionError("read_bytes")),
            patch.object(Path, "open", side_effect=AssertionError("Path.open")),
            patch("builtins.open", side_effect=AssertionError("open")),
            patch("io.open", side_effect=AssertionError("io.open")),
        ):
            result = json.loads(self.tool.func())
        self.assertEqual((result["total_files"], result["total_dirs"], result["total_bytes"]), (2, 1, 7))
        self.assertEqual(result["extensions"], {"": 1, ".pdf": 1})
        self.assertEqual({item["path"] for item in result["entries"]},
                         {"/visible", "/README", "/visible/paper.pdf"})

    def test_invalid_paths_never_scan(self):
        self.write("file.txt")
        for path in ("..", "/../outside", "/foo/../bar", "\\outside", "C:/outside",
                     "/file.txt:stream", "/skills", "skills/academic", "/SKILLS",
                     "/nested/skills", "/skills ", "/.git", "/.hidden", "/node_modules",
                     "/missing", "/file.txt", "/\0"):
            with self.subTest(path=path), patch("os.scandir", side_effect=AssertionError("must not scan")):
                self.assertIn("error", self.overview(path=path))

    def test_symlinks_are_rejected_and_not_counted(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_bytes(b"secret")
        self.write("skills/private.txt")
        try:
            (self.root / "escape").symlink_to(outside, target_is_directory=True)
            (self.root / "alias").symlink_to(self.root / "skills", target_is_directory=True)
            (self.root / "secret-link.txt").symlink_to(outside / "secret.txt")
        except OSError as error:
            self.skipTest(f"Symlink creation unavailable: {error}")
        for path in ("/escape", "/escape/subdir", "/alias"):
            self.assertIn("error", self.overview(path=path))
        result = self.overview()
        self.assertEqual((result["total_files"], result["total_dirs"]), (0, 0))
        self.assertEqual(result["entries"], [])

    @unittest.skipUnless(os.name == "nt", "Windows junction regression")
    def test_windows_junction_escape_is_rejected_and_not_scanned(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_bytes(b"secret")
        junction = self.root / "escape"
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.addCleanup(os.rmdir, junction)
        self.assertIn("error", self.overview(path="/escape"))
        self.assertIn("error", self.overview(path="/escape/subdir"))
        overview = self.overview()
        self.assertEqual((overview["total_files"], overview["total_dirs"]), (0, 0))
        self.assertEqual(overview["entries"], [])
        self.assertTrue((outside / "secret.txt").is_file())

    def test_depth_is_clamped_without_limiting_statistics(self):
        for depth in range(6):
            self.write("/".join(["nested"] * depth + [f"{depth}.txt"]))
        for requested, effective in ((-1, 1), (1, 1), (2, 2), (4, 4), (99, 4)):
            with self.subTest(depth=requested):
                result = self.overview(max_depth=requested)
                self.assertEqual((result["total_files"], result["total_dirs"], result["total_bytes"]), (6, 5, 6))
                self.assertEqual(max(entry["depth"] for entry in result["entries"]), effective - 1)
                self.assertFalse(result["scan_truncated"])
                self.assertFalse(result["entries_truncated"])
                self.assertEqual(result["entries"][0]["files"], 5)

    def test_entry_and_extension_caps_do_not_limit_statistics(self):
        for index in range(220):
            self.write(f"file-{index:03}.ext{index % 20}")
        for args, expected in (({}, 120), ({"max_entries": -1}, 10),
                               ({"max_entries": 12}, 12), ({"max_entries": 999}, 200)):
            with self.subTest(args=args):
                result = self.overview(**args)
                self.assertEqual(len(result["entries"]), expected)
                self.assertTrue(result["entries_truncated"])
                self.assertFalse(result["scan_truncated"])
                self.assertEqual((result["total_files"], result["total_bytes"]), (220, 220))
                self.assertEqual(len(result["extensions"]), 15)
                self.assertEqual(list(result["extensions"].values()), [11] * 15)

    def test_first_level_directories_remain_visible_with_many_children(self):
        for index in range(13):
            self.write(f"folder-{index:02}/child.txt")
        for index in range(130):
            self.write(f"folder-00/{index}.pdf")
        result = self.overview()
        self.assertEqual([entry["path"] for entry in result["entries"][:13]],
                         [f"/folder-{index:02}" for index in range(13)])
        self.assertTrue(result["entries_truncated"])
        self.assertEqual(result["entries"][0]["files"], 131)
        self.assertEqual(result["total_files"], 143)

    def test_directory_extension_summary_is_bounded(self):
        for index in range(20):
            self.write(f"folder/file.ext{index}")
        result = self.overview()
        folder = result["entries"][0]
        self.assertEqual(folder["files"], 20)
        self.assertEqual(len(folder["top_extensions"]), 5)
        self.assertEqual(len(result["extensions"]), 15)

    def test_scan_budget_and_exact_boundary(self):
        for index in range(5):
            self.write(f"{index}.txt")
        with patch("fireflyccw.writing.tools.MAX_OVERVIEW_SCAN_ITEMS", 5):
            self.assertFalse(self.overview()["scan_truncated"])
            self.write("extra.txt")
            result = self.overview()
        self.assertTrue(result["scan_truncated"])
        self.assertFalse(result["entries_truncated"])
        self.assertEqual((result["total_files"], result["total_bytes"]), (5, 5))

    def test_ignored_entries_still_consume_scan_budget(self):
        for index in range(12):
            self.write(f".hidden-{index}")
        with patch("fireflyccw.writing.tools.MAX_OVERVIEW_SCAN_ITEMS", 5):
            result = self.overview()
        self.assertTrue(result["scan_truncated"])
        self.assertEqual((result["total_files"], result["total_dirs"]), (0, 0))

    def test_scan_budget_leaves_accurate_partial_subtree_counts(self):
        for index in range(10):
            self.write(f"folder/{index}.txt")
        with patch("fireflyccw.writing.tools.MAX_OVERVIEW_SCAN_ITEMS", 4):
            result = self.overview()
        self.assertTrue(result["scan_truncated"])
        self.assertEqual((result["total_files"], result["total_dirs"]), (3, 1))
        self.assertEqual(result["entries"][0]["files"], 3)
        self.assertEqual(result["entries"][0]["top_extensions"], {".txt": 3})

    def test_empty_and_unreadable_directories(self):
        self.assertEqual(self.overview()["entries"], [])
        with patch("os.scandir", side_effect=PermissionError("unreadable")):
            result = self.overview()
        self.assertTrue(result["scan_truncated"])
        self.assertEqual(result["total_files"], 0)


class OverviewAgentTests(unittest.TestCase):
    def test_registration_and_recursion_budget_for_both_modes(self):
        with TemporaryDirectory(prefix="firefly-overview-agent-") as temporary:
            root = Path(temporary)
            for mode, external in (("writing", False), ("writing", True), ("chat", False)):
                with self.subTest(mode=mode, external=external):
                    model = OfflineModel()
                    with open_agent(
                        mode, session=f"probe-{external}", project="paper" if mode == "writing" else None,
                        model=model, data_root=root / "data",
                        workspace_dir=root / "workspace" if external else None,
                    ) as (agent, config):
                        self.assertEqual(config["recursion_limit"], 300 if mode == "writing" else 160)
                        agent.invoke({"messages": [{"role": "user", "content": "offline probe"}]}, config)
                    self.assertEqual("project_overview" in model.bound_tools, mode == "writing")
        self.assertIn("优先调用一次 project_overview", PROMPTS["writing"])
        self.assertIn("禁止对多个子目录逐一地毯式反复调用 ls", PROMPTS["writing"])
        self.assertNotIn("project_overview", PROMPTS["chat"])
