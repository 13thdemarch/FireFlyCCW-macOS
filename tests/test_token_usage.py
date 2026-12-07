"""Usage ledger, actual agent/worker collection and real WebEngine interactions."""

import asyncio
import calendar
import json
import sqlite3
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from deepagents.backends import FilesystemBackend
from langchain.agents.middleware.types import ModelResponse
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication

from fireflyccw.context import ContextMeter, compact_context, count_context, summarization_engine
from fireflyccw.conversation.store import ConversationStore
from fireflyccw.conversation.window import ConversationBridge, ConversationWindow
from fireflyccw.runtime import open_agent
from fireflyccw.smoke import OfflineModel
from fireflyccw.usage import TokenUsageStore, UsageBridge


class UsageModel(OfflineModel):
    model_name: str = "usage-test"
    measured: bool = True

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        message = AIMessage(content="正常回复", usage_metadata=(
            {"input_tokens": 80, "output_tokens": 20, "total_tokens": 100}
            if self.measured else None
        ))
        return ChatResult(generations=[ChatGeneration(message=message)])


class StreamingUsageModel(UsageModel):
    def _stream(self, messages, stop=None, run_manager=None, **kwargs):
        for text in ("正常", "回复"):
            yield ChatGenerationChunk(message=AIMessageChunk(content=text))
        yield ChatGenerationChunk(message=AIMessageChunk(content="", usage_metadata={
            "input_tokens": 80, "output_tokens": 20, "total_tokens": 100,
        }))


class DelegatingUsageModel(UsageModel):
    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if isinstance(messages[-1], HumanMessage) and messages[-1].content == "delegate":
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="", tool_calls=[{
                "name": "task", "args": {"description": "独立子任务", "subagent_type": "general-purpose"},
                "id": "delegate-call", "type": "tool_call",
            }], usage_metadata={"input_tokens": 80, "output_tokens": 20, "total_tokens": 100}))])
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class UsageFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-usage-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = TokenUsageStore(self.root)

    def record(self, stamp="2026-12-01T00:01:02+08:00", **kwargs):
        self.store.record(timestamp=datetime.fromisoformat(stamp),
                          **{"input_tokens": 80, "output_tokens": 20, **kwargs})


class StoreTests(UsageFixture):
    def test_initialization_is_cached_and_deleted_database_is_recreated(self):
        statements = []
        connect = sqlite3.connect

        def traced_connect(*args, **kwargs):
            conn = connect(*args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        with patch("fireflyccw.usage.sqlite3.connect", side_effect=traced_connect):
            self.record()
            self.store.month_summary(2026, 12)
            self.store.day_detail("2026-12-01")
            self.record()
            self.assertEqual(sum("PRAGMA journal_mode=WAL" in sql for sql in statements), 1)
            self.assertEqual(sum("CREATE TABLE" in sql for sql in statements), 1)
            self.assertEqual(sum("CREATE INDEX" in sql for sql in statements), 2)
            self.store.path.unlink()
            self.assertEqual(self.store.day_detail("2026-12-01")["calls"], 0)
            self.record()
            self.assertEqual(self.store.month_summary(2026, 12)["calls"], 1)
            self.assertEqual(sum("PRAGMA journal_mode=WAL" in sql for sql in statements), 2)
            self.assertEqual(sum("CREATE TABLE" in sql for sql in statements), 2)
            self.assertEqual(sum("CREATE INDEX" in sql for sql in statements), 4)

    def test_failed_initialization_is_not_cached(self):
        conn = sqlite3.connect(self.store.path)
        conn.set_authorizer(lambda action, *args:
                            sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_CREATE_TABLE else sqlite3.SQLITE_OK)
        with patch("fireflyccw.usage.sqlite3.connect", return_value=conn):
            with self.assertRaises(sqlite3.Error):
                self.record()
        self.assertFalse(self.store._initialized)
        self.record()
        self.assertEqual(self.store.day_detail("2026-12-01")["calls"], 1)

    def test_initialization_cache_is_shared_across_instances(self):
        statements = []
        real_connect = sqlite3.connect

        def traced_connect(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            connection.set_trace_callback(statements.append)
            return connection

        second = TokenUsageStore(self.root)
        with patch("fireflyccw.usage.sqlite3.connect", side_effect=traced_connect):
            self.store.record_safe(input_tokens=1)
            second.record_safe(input_tokens=1)
        self.assertEqual(sum("PRAGMA journal_mode=WAL" in sql for sql in statements), 1)
        self.assertEqual(sum("CREATE TABLE" in sql for sql in statements), 1)

    def test_record_safe_logs_warning_without_echoing_error(self):
        secret = "token-usage-private"
        with patch.object(self.store, "record", side_effect=OSError(secret)):
            with self.assertLogs("fireflyccw.usage", level="WARNING") as logs:
                self.store.record_safe(input_tokens=1)
        self.assertNotIn(secret, "\n".join(logs.output))

    def test_invalid_record_timestamp_falls_back_to_local_hour(self):
        for model in ("valid", "invalid", "blob"):
            self.record("2026-12-01T07:08:09+08:00", model=model)
        with closing(sqlite3.connect(self.store.path)) as conn, conn:
            conn.execute("UPDATE token_usage SET created_at=? WHERE model='invalid'", ("not-a-date",))
            conn.execute("UPDATE token_usage SET created_at=? WHERE model='blob'", (b"bad",))
        value = self.store.day_detail("2026-12-01")
        self.assertEqual(value["calls"], 3)
        self.assertEqual(value["total_tokens"], 300)
        self.assertEqual({row["model"]: row["time"] for row in value["records"]},
                         {"valid": "07:08:09", "invalid": "07:00:00", "blob": "07:00:00"})

    def test_month_calendar_levels_boundaries_and_defaults(self):
        for day, total in enumerate((10, 40, 70, 100), 1):
            self.record(f"2024-02-{day:02d}T12:00:00+08:00", input_tokens=total, output_tokens=0)
        self.record("2024-01-31T23:59:59+08:00")
        self.record("2024-03-01T00:00:00+08:00")
        value = self.store.month_summary(2024, 2)
        self.assertEqual(value["days_in_month"], 29)
        self.assertEqual(value["first_weekday"], 3)
        self.assertEqual([day["level"] for day in value["days"][:5]], [1, 2, 3, 4, 0])
        self.assertEqual(value["total_tokens"], 220)
        self.assertEqual(value["input_tokens"], 220)
        self.assertEqual(value["output_tokens"], 0)
        self.assertEqual(value["calls"], 4)
        self.assertEqual(value["active_days"], 4)
        self.assertEqual(value["peak_date"], "2024-02-04")
        self.assertEqual(value["peak_tokens"], 100)
        self.assertEqual(value["default_selected_date"], "2024-02-04")
        self.assertEqual(value["days"][-1]["date"], "2024-02-29")
        self.assertEqual(value["days"][-1]["weekday"], 3)
        self.assertEqual(self.store.month_summary(2023, 2)["default_selected_date"], "2023-02-01")
        now = datetime.now().astimezone()
        self.assertEqual(self.store.month_summary()["default_selected_date"], now.date().isoformat())
        self.assertEqual(self.store.month_summary(0, 0), self.store.month_summary())

    def test_day_models_locations_hours_periods_and_records(self):
        for hour in (0, 5, 6, 11, 12, 17, 18, 23):
            self.record(f"2026-12-01T{hour:02d}:01:02+08:00",
                        model="A" if hour < 12 else "B", provider="openai",
                        mode="chat" if hour < 12 else "writing",
                        conversation_id="chat" if hour < 12 else "writing",
                        conversation_title="周末计划" if hour < 12 else "看看这个项目里装的啥",
                        project_id="" if hour < 12 else "paper",
                        project_name="" if hour < 12 else "文献",
                        estimated=hour == 23)
        self.record("2026-12-01T23:01:02+08:00", source="compaction", mode="writing",
                    project_id="paper", project_name="文献", model="B")
        self.record("2026-12-02T00:00:00+08:00")
        value = self.store.day_detail("2026-12-01")
        self.assertEqual((value["input_tokens"], value["output_tokens"], value["total_tokens"]),
                         (720, 180, 900))
        self.assertEqual((value["calls"], value["estimated_calls"]), (9, 1))
        self.assertEqual(len(value["hourly"]), 24)
        self.assertEqual([row["hour"] for row in value["hourly"]], list(range(24)))
        self.assertEqual(value["hourly"][23]["label"], "23:00")
        self.assertEqual(value["hourly"][23]["total_tokens"], 200)
        self.assertEqual([row["total_tokens"] for row in value["periods"]], [200, 200, 200, 300])
        self.assertEqual([row["range"] for row in value["periods"]], ["00–06", "06–12", "12–18", "18–24"])
        self.assertEqual(value["by_model"][0]["total_tokens"], 400)
        self.assertEqual(value["by_model"][0]["share"], 44.4)
        self.assertEqual(len(value["by_model"]), 3, "Same model with distinct providers stays separate")
        labels = {row["label"] for row in value["by_location"]}
        self.assertIn("聊天 · 周末计划", labels)
        self.assertIn("写作 · 文献 / 看看这个项目里装的啥", labels)
        self.assertTrue(any("上下文压缩" in label for label in labels))
        self.assertEqual(value["records"][0]["source"], "compaction", "ID breaks same-second ties")
        self.assertEqual(value["records"][0]["time"], "23:01:02")
        self.assertTrue(value["records"][1]["estimated"])
        self.assertFalse(value["records_truncated"])
        empty = self.store.day_detail("2026-12-03")
        self.assertEqual(empty["calls"], 0)
        self.assertEqual(len(empty["hourly"]), 24)
        self.assertTrue(all(row["share"] == 0 for row in empty["periods"]))

    def test_validation_zero_normalization_metadata_and_timezone(self):
        for year, month in ((1969, 1), (2101, 1), (2024, 13), (2024, -1), ("2024", 1)):
            with self.subTest(year=year, month=month), self.assertRaises(ValueError):
                self.store.month_summary(year, month)
        for stamp in ("2026-2-01", "2026-02-30", "2026-13-01", "2026-12-01T12:00:00", "", "x"):
            with self.subTest(stamp=stamp), self.assertRaises(ValueError):
                self.store.day_detail(stamp)
        self.record(input_tokens=-1, output_tokens="bad", total_tokens=None)
        self.assertEqual(self.store.month_summary(2026, 12)["calls"], 0)
        self.record("2026-12-01T23:59:58-07:00", input_tokens="12", output_tokens=3.8,
                    model=" A \n B " + "x" * 150, conversation_title=" hello \t world ",
                    project_name="a\nb", total_tokens=-3)
        value = self.store.day_detail("2026-12-01")
        self.assertEqual(value["total_tokens"], 15)
        self.assertEqual(value["hourly"][23]["calls"], 1)
        self.assertEqual(value["records"][0]["location"], "聊天 · hello world")
        self.assertEqual(len(value["records"][0]["model"]), 120)
        with closing(sqlite3.connect(self.store.path)) as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(token_usage)")}
            self.assertFalse(columns & {"api_key", "prompt", "content", "response"})
            self.assertEqual(conn.execute("SELECT created_at FROM token_usage").fetchone()[0],
                             "2026-12-01T23:59:58-07:00")

    def test_deletion_preserves_snapshot_and_rename_does_not_split_location(self):
        conversations = ConversationStore(self.root)
        self.addCleanup(conversations.close)
        project = conversations.create_project(name="原项目")
        chat = conversations.create("chat")
        writing = conversations.create("writing", project_id=project["id"])
        for key, mode, title in ((chat, "chat", "原聊天"), (writing, "writing", "原会话")):
            self.record(mode=mode, conversation_id=key, conversation_title=title,
                        project_id=project["id"] if mode == "writing" else "",
                        project_name="原项目" if mode == "writing" else "")
        self.record("2026-12-01T12:00:00+08:00", conversation_id=chat, conversation_title="改名后")
        conversations.delete(chat)
        conversations.delete_project(project["id"])
        value = self.store.day_detail("2026-12-01")
        self.assertEqual(value["calls"], 3)
        self.assertEqual(len(value["by_location"]), 2)
        self.assertEqual(value["by_location"][0]["label"], "聊天 · 改名后")
        self.assertEqual(value["by_location"][0]["calls"], 2)
        self.assertIn("聊天 · 原聊天", {row["location"] for row in value["records"]})
        self.assertIn("写作 · 原项目 / 原会话", {row["location"] for row in value["records"]})

    def test_truncation_keeps_complete_totals_and_safe_failure(self):
        for index in range(201):
            self.record(input_tokens=index + 1, output_tokens=0)
        value = self.store.day_detail("2026-12-01")
        self.assertEqual(value["calls"], 201)
        self.assertEqual(value["total_tokens"], sum(range(1, 202)))
        self.assertEqual(len(value["records"]), 200)
        self.assertTrue(value["records_truncated"])
        self.assertEqual(value["records"][0]["input_tokens"], 201)
        for error in (sqlite3.OperationalError("blocked"), OSError("disk"), ValueError("bad")):
            with patch.object(self.store, "record", side_effect=error):
                self.store.record_safe(input_tokens=1)

    def test_concurrent_short_connections(self):
        self.store.month_summary(2026, 12)

        def work(index):
            store = TokenUsageStore(self.root)
            store.record(timestamp=datetime(2026, 12, 1), input_tokens=index + 1)
            return store.day_detail("2026-12-01")["calls"]

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertTrue(all(pool.map(work, range(24))))
        self.assertEqual(self.store.day_detail("2026-12-01")["calls"], 24)

    def test_json_bridge_success_and_sanitized_errors(self):
        bridge = UsageBridge(root=self.root)
        self.assertTrue(json.loads(bridge.monthSummary(2026, 12))["ok"])
        self.assertTrue(json.loads(bridge.dayDetail("2026-12-01"))["ok"])
        self.assertFalse(json.loads(bridge.monthSummary(1969, 1))["ok"])
        self.assertFalse(json.loads(bridge.dayDetail("invalid"))["ok"])
        with patch.object(bridge.store, "day_detail", side_effect=sqlite3.Error("PRIVATE")):
            raw = bridge.dayDetail("2026-12-01")
        self.assertNotIn("PRIVATE", raw)
        self.assertFalse(json.loads(raw)["ok"])


class CollectionTests(UsageFixture):
    def test_agent_chat_writing_real_and_estimated(self):
        for mode in ("chat", "writing"):
            for measured in (True, False):
                with self.subTest(mode=mode, measured=measured):
                    records = []
                    with open_agent(mode, session=f"{mode}-{measured}".lower(),
                                    project="paper" if mode == "writing" else None,
                                    model=UsageModel(measured=measured), data_root=self.root,
                                    on_usage=lambda **usage: records.append(usage)) as (agent, config):
                        result = agent.invoke({"messages": [HumanMessage(content="你好")]}, config)
                    self.assertEqual(result["messages"][-1].content, "正常回复")
                    self.assertEqual(len(records), 1)
                    self.assertEqual(records[0]["estimated"], not measured)
                    self.assertGreater(records[0]["total_tokens"], 0)
                    if measured:
                        self.assertEqual(records[0], {
                            "input_tokens": 80, "output_tokens": 20,
                            "total_tokens": 100, "estimated": False,
                        })

    def test_estimate_counts_system_messages_and_tools_and_callback_failure(self):
        records = []
        request = SimpleNamespace(
            system_message=SystemMessage(content="系统提示" * 10),
            messages=[HumanMessage(content="用户正文")],
            tools=[{"name": "lookup", "description": "查找工具", "parameters": {"type": "object"}}],
        )
        response = ModelResponse(result=[AIMessage(content="正文回复")])
        meter = ContextMeter(on_usage=lambda **value: records.append(value))
        meter.wrap_model_call(request, lambda _: response)
        self.assertEqual(records[0]["input_tokens"], count_context(
            [request.system_message, *request.messages], tools=request.tools))
        self.assertEqual(records[0]["output_tokens"], count_context(response.result))
        with patch.object(meter, "on_usage", side_effect=RuntimeError("consumer failed")):
            self.assertIs(meter.wrap_model_call(request, lambda _: response).model_response, response)

    def test_partial_total_only_and_zero_metadata(self):
        request = SimpleNamespace(system_message=None, messages=[HumanMessage(content="输入")], tools=[])
        for usage, expected in (
            ({"input_tokens": 9}, (9, 0, 9, False)),
            ({"output_tokens": 4}, (0, 4, 4, False)),
            ({"total_tokens": 30}, (0, 0, 30, False)),
            ({"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}, None),
        ):
            with self.subTest(usage=usage):
                records = []
                response = ModelResponse(result=[AIMessage(content="输出")])
                response.result[0].usage_metadata = usage
                ContextMeter(on_usage=lambda **value: records.append(value)).wrap_model_call(
                    request, lambda _: response,
                )
                row = records[0]
                if expected is None:
                    self.assertTrue(row["estimated"])
                    self.assertGreater(row["total_tokens"], 0)
                else:
                    self.assertEqual(tuple(row[key] for key in (
                        "input_tokens", "output_tokens", "total_tokens", "estimated",
                    )), expected)

    def test_tool_loop_records_each_model_call_once(self):
        records = []
        with open_agent("chat", model=OfflineModel(), data_root=self.root,
                        on_usage=lambda **usage: records.append(usage)) as (agent, config):
            result = agent.invoke({"messages": [HumanMessage(content="写入测试")]}, config)
        self.assertEqual(result["messages"][-1].content, "offline-ok")
        self.assertEqual(len(records), 2)
        self.assertTrue(all(row["estimated"] and row["total_tokens"] > 0 for row in records))

    def test_async_meter_collection(self):
        records = []
        request = SimpleNamespace(system_message=None, messages=[HumanMessage(content="你好")], tools=[])
        response = ModelResponse(result=[AIMessage(content="回复", usage_metadata={
            "input_tokens": 3, "output_tokens": 2, "total_tokens": 5,
        })])

        async def invoke():
            async def handler(_):
                return response
            return await ContextMeter(on_usage=lambda **usage: records.append(usage)).awrap_model_call(request, handler)

        self.assertIs(asyncio.run(invoke()).model_response, response)
        self.assertEqual(records, [{"input_tokens": 3, "output_tokens": 2,
                                    "total_tokens": 5, "estimated": False}])

    def test_delegated_model_calls_are_included_without_duplicates(self):
        records = []
        with open_agent("chat", model=DelegatingUsageModel(), data_root=self.root,
                        on_usage=lambda **usage: records.append(usage)) as (agent, config):
            result = agent.invoke({"messages": [HumanMessage(content="delegate")]}, config)
        self.assertEqual(result["messages"][-1].content, "正常回复")
        self.assertEqual(len(records), 3)
        self.assertEqual(sum(row["total_tokens"] for row in records), 300)
        tool = next(message for message in result["messages"] if isinstance(message, ToolMessage))
        self.assertIn("正常回复", tool.content)

    def test_automatic_compaction_and_model_are_separate_calls(self):
        records = []
        with open_agent("chat", model=UsageModel(), context_window=64000, data_root=self.root,
                        on_usage=lambda **usage: records.append(usage)) as (agent, config):
            result = agent.invoke({"messages": [
                HumanMessage(content="很长的历史内容" * 20000),
                AIMessage(content="很长的历史回复" * 12000),
                HumanMessage(content="现在继续"),
            ]}, config)
        self.assertEqual(result["messages"][-1].content, "正常回复")
        summaries = [row for row in records if row.get("source") == "compaction"]
        normal = [row for row in records if row.get("source") != "compaction"]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(len(normal), 1)
        self.assertTrue(summaries[0]["estimated"])
        self.assertFalse(normal[0]["estimated"])

    def test_summary_and_manual_compaction_are_recorded(self):
        backend = FilesystemBackend(root_dir=self.root, virtual_mode=True)
        messages = [HumanMessage(content="历史事实" * 1500, id="h1"),
                    AIMessage(content="历史答复" * 1500, id="a1"),
                    HumanMessage(content="最近一问", id="h2")]
        records, updates = [], []
        agent = SimpleNamespace(
            get_state=lambda _: SimpleNamespace(next=(), values={"messages": messages}),
            update_state=lambda config, value: updates.append(value),
        )
        result = compact_context(agent, {}, UsageModel(), backend, 10000,
                                 on_usage=lambda **usage: records.append(usage))
        self.assertIsNotNone(result)
        self.assertLess(result[1], result[0])
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["source"], "compaction")
        self.assertTrue(records[0]["estimated"])
        self.assertEqual(len(updates), 1)
        engine = summarization_engine(UsageModel(), backend, 10000,
                                      on_usage=lambda **usage: records.append(usage))
        self.assertTrue(engine._create_summary(messages))
        self.assertEqual(len(records), 2)


class UsageQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if QApplication.instance() is None:
            QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="firefly-usage-ui-")
        self.root = Path(self.temporary.name)
        self.window = self.bridge = None
        self.owner = QObject()

    def until(self, predicate, seconds=20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.fail("Timed out waiting for usage state")

    def js(self, code):
        loop, results = QEventLoop(), []
        self.window.view.page().runJavaScript(code, lambda value: (results.append(value), loop.quit()))
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        self.assertTrue(results, "WebEngine did not return")
        return results[0]

    def tearDown(self):
        if self.bridge:
            self.until(lambda: self.bridge.worker is None)
            self.bridge.store.close()
        if self.window:
            self.window.review.timer.stop()
            self.window.hide()
            self.window.deleteLater()
        self.owner.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.temporary.cleanup()

    def test_worker_title_snapshot_signal_and_write_failure(self):
        self.bridge = bridge = ConversationBridge(self.owner, root=self.root,
                                                  model_factory=lambda mode: UsageModel())
        bridge.usage_bridge = UsageBridge(self.owner, root=self.root)
        notifications = []
        bridge.usage_bridge.updated.connect(lambda: notifications.append(True))
        bridge.send("首条消息自动标题")
        self.until(lambda: bridge.worker is None)
        today = datetime.now().astimezone().date().isoformat()
        value = bridge.usage_bridge.store.day_detail(today)
        self.assertEqual(value["calls"], 1)
        self.assertEqual(value["records"][0]["location"], "聊天 · 首条消息自动标题")
        self.assertEqual(value["records"][0]["model"], "usage-test")
        self.assertEqual(len(notifications), 1)
        project = bridge.store.create_project(name="论文项目")
        key = bridge.store.create("writing", project_id=project["id"])
        bridge.selectConversation(key)
        bridge.send("写作首条标题")
        self.until(lambda: bridge.worker is None)
        value = bridge.usage_bridge.store.day_detail(today)
        self.assertIn("写作 · 论文项目 / 写作首条标题", {r["location"] for r in value["records"]})
        with patch.object(TokenUsageStore, "record", side_effect=sqlite3.OperationalError("disk")):
            bridge.send("统计失败仍回复")
            self.until(lambda: bridge.worker is None)
        self.assertEqual(bridge.store.messages(key)[-1]["content"], "正常回复")
        self.assertEqual(bridge.store.messages(key)[-1]["role"], "assistant")
        self.assertEqual(len(notifications), 3)

    def test_streaming_worker_records_usage_once(self):
        self.bridge = bridge = ConversationBridge(self.owner, root=self.root,
                                                  model_factory=lambda mode: StreamingUsageModel())
        bridge.send("流式调用")
        self.until(lambda: bridge.worker is None)
        value = TokenUsageStore(self.root).day_detail(datetime.now().astimezone().date().isoformat())
        self.assertEqual(value["calls"], 1)
        self.assertEqual(value["total_tokens"], 100)
        self.assertEqual(value["estimated_calls"], 0)
        self.assertEqual(bridge.store.messages(bridge.active["chat"])[-1]["content"], "正常回复")

    def test_compose_worker_updates_ledger_and_main_thread_signal(self):
        self.bridge = bridge = ConversationBridge(self.owner, root=self.root,
                                                  model_factory=lambda mode: UsageModel())
        bridge.usage_bridge = UsageBridge(self.owner, root=self.root)
        notifications = []
        bridge.usage_bridge.updated.connect(lambda: notifications.append(True))
        bridge.send("压缩会话")
        self.until(lambda: bridge.worker is None)
        key = bridge.active["chat"]
        with open_agent("chat", session=key, model=UsageModel(), data_root=self.root) as (agent, config):
            agent.update_state(config, {"messages": [
                HumanMessage(content="之前的详细历史" * 1500, id="old-human"),
                AIMessage(content="之前的详细回复" * 1500, id="old-ai"),
                HumanMessage(content="最新问题", id="recent"),
            ]})
        bridge.send("/compose")
        self.until(lambda: bridge.worker is None)
        value = bridge.usage_bridge.store.day_detail(datetime.now().astimezone().date().isoformat())
        records = [record for record in value["records"] if record["source"] == "compaction"]
        self.assertEqual(len(records), 1)
        self.assertIn("聊天 · 压缩会话（上下文压缩）", records[0]["location"])
        self.assertEqual(len(notifications), 2)

    def make_window(self):
        self.window = ConversationWindow(
            root=self.root, model_factory=lambda mode: UsageModel(),
            settings_path=self.root / ".env", settings_environ={},
        )
        self.bridge = self.window.bridge
        self.window.show()
        self.until(lambda: self.js("Boolean(window.fireflyUIState && window.usageUI)"))
        self.js("document.getElementById('config').click()")
        self.until(lambda: self.js("document.getElementById('settings-dialog').open"))
        self.js("document.querySelector('[data-settings-section=usage]').click()")

    def ready_date(self, stamp):
        return self.js(f"document.getElementById('usage-day-detail').dataset.date === '{stamp}'"
                       " && document.getElementById('usage-day-detail').getAttribute('aria-busy') === 'false'")

    def test_webengine_error_recovery_and_hidden_page_does_not_refresh(self):
        self.make_window()
        today = datetime.now().astimezone().date().isoformat()
        self.until(lambda: self.ready_date(today))
        with patch.object(self.window.usage.store, "month_summary", side_effect=sqlite3.Error("PRIVATE")):
            self.window.usage.updated.emit()
            self.until(lambda: self.js("!document.getElementById('usage-status').hidden"))
            self.assertNotIn("PRIVATE", self.js("document.getElementById('usage-status').textContent"))
            self.assertEqual(self.js("document.querySelectorAll('.usage-day').length"), 0)
        self.window.usage.updated.emit()
        self.until(lambda: self.js("document.querySelectorAll('.usage-day').length > 0"))
        self.until(lambda: self.ready_date(today))
        with patch.object(self.window.usage.store, "day_detail", side_effect=sqlite3.Error("PRIVATE")):
            self.js("document.querySelector('.usage-day').click()")
            self.until(lambda: self.js("!document.getElementById('usage-status').hidden"))
            self.assertTrue(self.js("document.getElementById('usage-breakdown').hidden"))
        self.js("document.querySelector('.usage-day').click()")
        self.until(lambda: self.js("document.getElementById('usage-status').hidden"))
        self.js("document.querySelector('[data-settings-section=general]').click()")
        with patch.object(self.window.usage.store, "month_summary",
                          wraps=self.window.usage.store.month_summary) as query:
            self.window.usage.updated.emit()
            self.js("Boolean(window.usageUI)")
            query.assert_not_called()
        self.js("document.getElementById('settings-close').click()")
        with patch.object(self.window.usage.store, "month_summary",
                          wraps=self.window.usage.store.month_summary) as query:
            self.window.usage.updated.emit()
            self.js("Boolean(window.usageUI)")
            query.assert_not_called()

    def test_webengine_calendar_details_navigation_refresh_themes_and_width(self):
        now = datetime.now().astimezone()
        prefix = now.strftime("%Y-%m")
        ledger = TokenUsageStore(self.root)
        for day, total in enumerate((10, 40, 70, 100), 1):
            ledger.record(timestamp=now.replace(day=day, hour=(day - 1) * 6, minute=2, second=3),
                          model=f"模型-{day}", input_tokens=total - 2, output_tokens=2,
                          mode="writing" if day == 2 else "chat", project_name="文献",
                          project_id="paper" if day == 2 else "", conversation_id=str(day),
                          conversation_title="论文会话" if day == 2 else "周末计划", estimated=day == 2)
        self.make_window()
        self.until(lambda: self.ready_date(now.date().isoformat()))
        self.assertTrue(self.js("document.getElementById('preferences-status').hidden"))
        length = calendar.monthrange(now.year, now.month)[1]
        self.assertEqual(self.js("document.querySelectorAll('.usage-day').length"), length)
        self.assertEqual(self.js("Array.from(document.querySelectorAll('.usage-day')).slice(0,5)"
                                 ".map(x=>Array.from(x.classList).find(name=>name.startsWith('level-'))).join(',')"),
                         "level-1,level-2,level-3,level-4,level-0")
        self.assertEqual(self.js("document.querySelectorAll('.usage-day.level-0 small').length"), 0)
        self.assertEqual(self.js("document.querySelectorAll('.usage-day:not(.level-0) small').length"), 4)
        self.assertTrue(self.js("Array.from(document.querySelectorAll('.usage-day.level-0')).every(x=>"
                                "x.textContent === String(Number(x.dataset.date.slice(-2)))"
                                " && x.title.includes('0 Token · 0 次调用')"
                                " && x.getAttribute('aria-label') === x.title)"))
        self.assertEqual(self.js("document.querySelectorAll('.usage-day.today').length"), 1)
        self.assertEqual(self.js("document.querySelector('.usage-day.today').dataset.date"), now.date().isoformat())
        self.assertEqual(self.js("document.querySelector('.usage-day.today').getAttribute('aria-current')"), "date")
        self.assertEqual(self.js("document.querySelectorAll('#usage-heatmap > span').length"),
                         calendar.monthrange(now.year, now.month)[0])
        for day, model, location, hour in ((1, "模型-1", "聊天 · 周末计划", "00"), (2, "模型-2", "写作 · 文献 / 论文会话", "06")):
            stamp = f"{prefix}-{day:02d}"
            self.js(f"document.querySelector('.usage-day[data-date=\"{stamp}\"]').click()")
            self.until(lambda: self.ready_date(stamp))
            self.assertIn(model, self.js("document.getElementById('usage-models').textContent"))
            self.assertIn(location, self.js("document.getElementById('usage-locations').textContent"))
            self.assertIn(f"{hour}:02:03", self.js("document.getElementById('usage-records').textContent"))
            self.assertEqual(self.js("document.querySelectorAll('.usage-hour').length"), 24)
            self.assertEqual(self.js("document.querySelectorAll('.usage-period').length"), 4)
            self.assertEqual(self.js("document.querySelector('.usage-hour.peak > span').textContent"), hour)
            self.assertEqual(self.js("document.querySelector('.usage-day[aria-pressed=true]').dataset.date"), stamp)
            self.assertEqual(self.js("document.querySelector('.usage-day.today').dataset.date"), now.date().isoformat())
            if stamp != now.date().isoformat():
                self.assertEqual(self.js("document.querySelector('.usage-day.today').getAttribute('aria-pressed')"), "false")
        self.assertFalse(self.js("document.getElementById('usage-estimated').hidden"))
        self.assertIn("本地估算", self.js("document.getElementById('usage-records').textContent"))
        ledger.record(timestamp=now.replace(day=2), input_tokens=300, model="<b>literal</b>",
                      conversation_title="<img src=x onerror=alert(1)>")
        self.window.usage.updated.emit()
        self.until(lambda: self.js("document.getElementById('usage-models').textContent.includes('<b>literal</b>')"))
        self.assertEqual(self.js("document.querySelectorAll('#usage-models b, #usage-locations img').length"), 0)
        self.assertEqual(self.js("document.getElementById('usage-day-detail').dataset.date"), f"{prefix}-02")
        colors = []
        for theme in ("dark", "light"):
            self.js(f"document.documentElement.dataset.theme='{theme}'")
            if colors:
                self.until(lambda: self.js(
                    "getComputedStyle(document.querySelector('.usage-day.level-4')).backgroundColor"
                ) != colors[-1])
            colors.append(self.js("getComputedStyle(document.querySelector('.usage-day.level-4')).backgroundColor"))
            self.assertEqual(self.js("new Set(Array.from(document.querySelectorAll('.usage-legend i')).map(x=>getComputedStyle(x).backgroundColor)).size"), 5)
            self.assertTrue(self.js("(() => {const day = document.querySelector('.usage-day.today');"
                                    "const marker = getComputedStyle(day, '::after');"
                                    "return marker.content === '\"\"' && marker.width === '5px'"
                                    " && marker.backgroundColor === getComputedStyle(day).color;})()"))
            self.window.resize(780, 560)
            self.app.processEvents()
            self.assertTrue(self.js("document.getElementById('usage-settings').scrollWidth <= document.getElementById('usage-settings').clientWidth"))
            self.assertFalse(self.window.view.grab().isNull())
        self.assertNotEqual(*colors)
        self.js(f"document.querySelector('.usage-day[data-date=\"{prefix}-05\"]').click()")
        self.until(lambda: self.ready_date(f"{prefix}-05"))
        self.assertFalse(self.js("document.getElementById('usage-empty').hidden"))
        self.assertTrue(self.js("document.getElementById('usage-breakdown').hidden"))
        previous = now.replace(day=1) - timedelta(days=1)
        self.js("document.getElementById('usage-prev').click()")
        self.until(lambda: self.ready_date(previous.strftime("%Y-%m-01")))
        self.assertEqual(self.js("document.querySelectorAll('.usage-day').length"), previous.day)
        self.assertEqual(self.js("document.querySelectorAll('.usage-day.today').length"), 0)
        self.js("document.getElementById('usage-next').click()")
        self.until(lambda: self.ready_date(now.date().isoformat()))
        self.js("document.getElementById('usage-next').click()")
        next_month = (now.replace(day=28) + timedelta(days=4)).replace(day=1)
        self.until(lambda: self.ready_date(next_month.strftime("%Y-%m-%d")))
        self.js("document.getElementById('usage-prev').click()")
        self.until(lambda: self.ready_date(now.date().isoformat()))
        self.js("document.getElementById('usage-next').click(); document.getElementById('usage-today').click()")
        self.until(lambda: self.ready_date(now.date().isoformat()))
        self.assertEqual(self.js("document.querySelectorAll('.usage-day').length"), length)

    def test_webengine_tiny_nonzero_hour_remains_visible(self):
        now = datetime.now().astimezone()
        ledger = TokenUsageStore(self.root)
        for hour, tokens in ((0, 500_000), (1, 500)):
            ledger.record(timestamp=now.replace(hour=hour), input_tokens=tokens)
        self.make_window()
        self.until(lambda: self.ready_date(now.date().isoformat()))
        self.assertEqual(self.js("document.querySelectorAll('.usage-hour.active').length"), 2)
        self.assertTrue(self.js("document.querySelectorAll('.usage-hour')[0].classList.contains('peak')"))
        self.assertTrue(self.js("document.querySelectorAll('.usage-hour')[1].classList.contains('active')"))
        self.assertEqual(self.js("document.querySelectorAll('.usage-hour-bar')[1].style.height"), "0.1%")
        for theme in ("dark", "light"):
            self.js(f"document.documentElement.dataset.theme='{theme}'")
            self.assertEqual(self.js("getComputedStyle(document.querySelectorAll('.usage-hour-bar')[1]).minHeight"), "3px")
            self.until(lambda: self.js(
                "document.querySelectorAll('.usage-hour-bar')[1].getBoundingClientRect().height"
            ) >= 3)
            self.assertGreaterEqual(self.js("document.querySelectorAll('.usage-hour-bar')[1].getBoundingClientRect().height"), 3)
            self.assertTrue(self.js("Array.from(document.querySelectorAll('.usage-hour')).slice(2).every(x=>"
                                    "!x.classList.contains('active')"
                                    " && x.querySelector('.usage-hour-bar').getBoundingClientRect().height === 0)"))


if __name__ == "__main__":
    unittest.main()
