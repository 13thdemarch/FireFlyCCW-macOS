"""User-facing bridge errors are translated at the boundary."""

import json
import unittest
from types import SimpleNamespace

from fireflyccw.i18n import reset_missing, set_language
from fireflyccw.memory.bridge import MemoryBridge
from fireflyccw.writing.novel_bridge import NovelBridge
from fireflyccw.writing.reading_bridge import ReadingBridge


class BridgeErrorTranslationTests(unittest.TestCase):
    def setUp(self):
        set_language("en-US")
        reset_missing()

    def tearDown(self):
        set_language("zh-CN")
        reset_missing()

    def test_memory_bridge_error_is_translated(self):
        payload = json.loads(MemoryBridge._error(ValueError("记忆节点不存在。")))
        self.assertEqual(payload, {"ok": False, "error": "The memory node does not exist."})

    def test_reading_bridge_error_is_translated(self):
        payload = json.loads(ReadingBridge._error(ValueError("paper_key 不能为空。")))
        self.assertEqual(payload, {"ok": False, "error": "paper_key cannot be empty."})

    def test_novel_bridge_run_error_is_translated(self):
        def fail(project_id):
            raise ValueError("query 必须为字符串。")

        owner = SimpleNamespace(
            mode="writing",
            active_project="project",
            store=SimpleNamespace(get_project=fail),
        )
        payload = json.loads(NovelBridge._run(SimpleNamespace(owner=owner), lambda store: {}))
        self.assertEqual(payload, {"ok": False, "error": "query must be a string."})

    def test_unknown_error_text_passes_through(self):
        payload = json.loads(MemoryBridge._error(ValueError("disk I/O error")))
        self.assertEqual(payload, {"ok": False, "error": "disk I/O error"})


if __name__ == "__main__":
    unittest.main()
