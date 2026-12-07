"""Full-response and SQL-plan regressions for package A's usage aggregation."""

import json
import random
import sqlite3
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fireflyccw.usage import TokenUsageStore, UsageBridge


TOKEN_KEYS = ("input_tokens", "output_tokens", "total_tokens")
TOTAL_KEYS = (*TOKEN_KEYS, "calls")
LOCATION_KEYS = ("mode", "source", "project_id", "conversation_id")


def legacy_detail(store, stamp):
    """The pre-optimization Python aggregation, independent of the production helpers."""
    with store._connect() as conn:
        rows = [dict(row) for row in conn.execute(
            "SELECT * FROM token_usage WHERE local_date=? ORDER BY created_at DESC, id DESC",
            (stamp,))]

    def totals(items):
        return {key: sum(item[key] for item in items) for key in TOTAL_KEYS}

    def location(row):
        title = row["conversation_title"] or "新对话"
        label = f"聊天 · {title}"
        if row["mode"] == "writing":
            label = f"写作 · {row['project_name'] or '新项目'} / {title}"
        return label + ("（上下文压缩）" if row["source"] == "compaction" else "")

    hourly = [{"hour": hour, "label": f"{hour:02d}:00", **totals([])} for hour in range(24)]
    models, locations = {}, {}
    for row in rows:
        model = models.setdefault((row["model"], row["provider"]), {
            "model": row["model"], "provider": row["provider"], **totals([])})
        place = locations.setdefault(tuple(row[key] for key in LOCATION_KEYS), {
            **{key: row[key] for key in (*LOCATION_KEYS, "project_name", "conversation_title")},
            "label": location(row), **totals([])})
        for target in (model, place, hourly[row["local_hour"]]):
            for key in TOKEN_KEYS:
                target[key] += row[key]
            target["calls"] += 1
    total = totals(hourly)

    def share(item):
        return {**item, "share": round(item["total_tokens"] * 100 / total["total_tokens"], 1)
                if total["total_tokens"] else 0}

    periods = []
    for index, (key, label) in enumerate((
        ("night", "凌晨"), ("morning", "上午"), ("afternoon", "下午"), ("evening", "晚上"),
    )):
        start = index * 6
        span = f"{start:02d}–{start + 6:02d}"
        periods.append(share({"key": key, "label": f"{label} {span}", "range": span,
                              **totals(hourly[start:start + 6])}))
    records = []
    for row in rows[:200]:
        try:
            clock = datetime.fromisoformat(row["created_at"]).strftime("%H:%M:%S")
        except (ValueError, TypeError):
            clock = f"{row['local_hour']:02d}:00:00"
        records.append({
            "time": clock, "model": row["model"], "location": location(row),
            "source": row["source"], **{key: row[key] for key in TOKEN_KEYS},
            "estimated": bool(row["estimated"]),
        })
    return {
        "date": stamp, **total, "estimated_calls": sum(row["estimated"] for row in rows),
        "by_model": [share(item) for item in sorted(models.values(), key=lambda x: -x["total_tokens"])],
        "by_location": [share(item) for item in sorted(locations.values(), key=lambda x: -x["total_tokens"])],
        "hourly": hourly, "periods": periods, "records_truncated": len(rows) > 200,
        "records": records,
    }


class UsagePerformanceTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="firefly-usage-performance-")
        self.addCleanup(temporary.cleanup)
        self.store = TokenUsageStore(Path(temporary.name))

    def insert(self, records):
        defaults = {
            "created_at": "2026-12-01T12:00:00+08:00", "local_date": "2026-12-01",
            "local_hour": 12, "mode": "chat", "source": "model", "model": "A",
            "provider": "", "project_id": "", "project_name": "", "conversation_id": "",
            "conversation_title": "", "input_tokens": 80, "output_tokens": 20,
            "total_tokens": 100, "estimated": 0,
        }
        with self.store._connect() as conn:
            conn.executemany(
                f"INSERT INTO token_usage ({','.join(defaults)}) "
                f"VALUES ({','.join('?' for _ in defaults)})",
                [tuple({**defaults, **record}[key] for key in defaults) for record in records])

    def assert_legacy_json(self, stamp="2026-12-01"):
        expected = legacy_detail(self.store, stamp)
        actual = self.store.day_detail(stamp)
        self.assertEqual(json.dumps(actual, ensure_ascii=False, sort_keys=True),
                         json.dumps(expected, ensure_ascii=False, sort_keys=True))
        return actual

    def test_complete_json_with_mixed_groups_dates_and_snapshots(self):
        rng = random.Random(613)
        records = []
        for index in range(2500):
            hour = rng.randrange(24)
            records.append({
                "created_at": f"2026-12-01T{hour:02d}:{index % 60:02d}:00"
                              + ("-07:00" if index % 3 else "+08:00"),
                "local_hour": hour,
                "mode": rng.choice(("chat", "writing", "")),
                "source": rng.choice(("model", "compaction")),
                "model": rng.choice(("A", "B", "模型", "")),
                "provider": rng.choice(("", "openai", "anthropic")),
                "project_id": rng.choice(("", "p1", "p2")),
                "conversation_id": rng.choice(("", "c1", "c2")),
                "project_name": f"项目 {index}" if index % 4 else "",
                "conversation_title": f"<title-{index}>" if index % 5 else "",
                "input_tokens": rng.randrange(1000), "output_tokens": rng.randrange(100),
                "total_tokens": rng.randrange(1, 1500), "estimated": index % 2,
            })
        records.extend([
            {"local_date": "2026-11-30", "total_tokens": 999999},
            {"local_date": "2026-12-02", "total_tokens": 888888},
            {"created_at": "invalid", "local_hour": 5, "model": "invalid"},
            {"created_at": b"blob", "local_hour": 6, "model": "blob"},
        ])
        self.insert(records)
        value = self.assert_legacy_json()
        self.assertEqual(value["calls"], 2502)
        bridge = UsageBridge(root=self.store.path.parent)
        self.assertEqual(json.loads(bridge.dayDetail("2026-12-01")), {"ok": True, **value})

    def test_equal_totals_use_latest_timestamp_then_id_and_latest_names(self):
        self.insert([
            {"model": "A", "conversation_id": "a", "conversation_title": "old"},
            {"model": "B", "conversation_id": "b", "conversation_title": "B",
             "total_tokens": 300},
            {"model": "A", "conversation_id": "a", "conversation_title": "new"},
            {"model": "A", "conversation_id": "a", "conversation_title": "late insertion",
             "created_at": "2026-12-01T01:00:00+08:00", "local_hour": 1},
            {"model": "C", "provider": "p", "conversation_id": "c", "total_tokens": 300,
             "created_at": "2026-12-01T11:00:00+08:00", "local_hour": 11},
            {"model": "A", "provider": "p", "conversation_id": "d", "total_tokens": 300,
             "created_at": "2026-12-01T13:00:00+08:00", "local_hour": 13},
        ])
        value = self.assert_legacy_json()
        self.assertEqual([(row["model"], row["provider"]) for row in value["by_model"]],
                         [("A", "p"), ("A", ""), ("B", ""), ("C", "p")])
        self.assertEqual([row["conversation_id"] for row in value["by_location"]],
                         ["d", "a", "b", "c"])
        self.assertEqual(value["by_location"][1]["conversation_title"], "new")

    def test_latest_writing_snapshot_is_not_max_id_or_alphabetical_name(self):
        self.insert([
            {"mode": "writing", "project_name": "zzz", "conversation_title": "zzz"},
            {"mode": "writing", "project_name": "aaa", "conversation_title": "aaa"},
            {"mode": "writing", "project_name": "outdated", "conversation_title": "outdated",
             "created_at": "2026-12-01T01:00:00+08:00", "local_hour": 1},
            {"mode": "writing", "source": "compaction", "project_name": "压缩项目"},
        ])
        value = self.assert_legacy_json()
        self.assertEqual(value["by_location"][0]["label"], "写作 · aaa / aaa")
        self.assertEqual(value["by_location"][1]["label"], "写作 · 压缩项目 / 新对话（上下文压缩）")

    def test_percentages_keep_python_half_even_rounding(self):
        self.insert([
            {"model": str(index), "conversation_id": str(index), "total_tokens": total,
             "local_hour": index * 6}
            for index, total in enumerate((1, 1, 7, 7))
        ])
        value = self.assert_legacy_json()
        self.assertEqual([item["share"] for item in value["periods"]], [6.2, 6.2, 43.8, 43.8])
        self.assertEqual([item["share"] for item in value["by_model"]], [43.8, 43.8, 6.2, 6.2])

    def test_empty_and_detail_limit_boundaries_preserve_full_totals(self):
        for count in (0, 1, 199, 200, 201, 1500):
            with self.subTest(count=count):
                with self.store._connect() as conn:
                    conn.execute("DELETE FROM token_usage")
                self.insert([{"input_tokens": i + 1, "total_tokens": i + 21,
                              "estimated": i % 2} for i in range(count)])
                value = self.assert_legacy_json()
                self.assertEqual(value["calls"], count)
                self.assertEqual(len(value["records"]), min(200, count))
                self.assertEqual(value["records_truncated"], count > 200)
                self.assertEqual(value["estimated_calls"], count // 2)

    def test_sums_keep_python_integer_precision_beyond_sqlite_integer_range(self):
        for split in ({}, {"local_hour": 1}, {"local_hour": 1, "model": "B"}):
            with self.subTest(split=split):
                with self.store._connect() as conn:
                    conn.execute("DELETE FROM token_usage")
                tokens = dict.fromkeys(TOKEN_KEYS, 2**63 - 1)
                self.insert([tokens, {**tokens, **split},
                             {"model": "small", "conversation_id": "small",
                              "total_tokens": 9}])
                self.assert_legacy_json()

    def test_overflow_group_order_is_numeric_and_preserves_same_total_ties(self):
        self.insert([
            {"model": model, "conversation_id": model, "total_tokens": 2**63 - 1}
            for model, count in (("A", 2), ("B", 10), ("C", 11), ("D", 11))
            for _ in range(count)
        ])
        value = self.assert_legacy_json()
        self.assertEqual([item["model"] for item in value["by_model"]], ["D", "C", "B", "A"])
        self.assertEqual([item["conversation_id"] for item in value["by_location"]],
                         ["D", "C", "B", "A"])

    def test_sql_aggregation_bounded_rows_and_indexed_detail_plan(self):
        self.insert([{"model": f"model-{i % 3}", "conversation_id": f"c-{i % 7}",
                      "local_hour": i % 24} for i in range(3000)])
        queries = []
        connect = self.store._connect

        @contextmanager
        def counted_connect():
            with connect() as conn:
                def trace(sql):
                    if sql.lstrip().upper().startswith(("SELECT", "WITH")):
                        queries.append({"sql": sql, "rows": 0})

                def row_factory(cursor, row):
                    queries[-1]["rows"] += 1
                    return sqlite3.Row(cursor, row)

                conn.set_trace_callback(trace)
                conn.row_factory = row_factory
                yield conn

        with patch.object(self.store, "_connect", counted_connect):
            value = self.store.day_detail("2026-12-01")
        self.assertEqual(value["calls"], 3000)
        self.assertEqual(len(queries), 4)
        self.assertEqual([query["rows"] for query in queries], [24, 3, 7, 201])
        for query in queries[:3]:
            self.assertIn("GROUP BY", query["sql"])
            self.assertIn("SUM(", query["sql"])
        detail = queries[-1]["sql"]
        self.assertIn("LIMIT 201", detail)
        self.assertIn("ORDER BY created_at DESC, id DESC", detail)
        with connect() as conn:
            plans = [row["detail"] for row in conn.execute("EXPLAIN QUERY PLAN " + detail)]
        self.assertTrue(any("SEARCH" in plan and "token_usage_date_created" in plan for plan in plans),
                        plans)
        self.assertFalse(any("TEMP B-TREE" in plan for plan in plans), plans)

    def test_index_migrates_existing_ledger_idempotently_and_recreates_after_delete(self):
        self.insert([{"conversation_title": "saved"}])
        with self.store._connect() as conn:
            conn.execute("DROP INDEX token_usage_date_created")
        for _ in range(2):
            self.store = TokenUsageStore(self.store.path.parent)
            self.assert_legacy_json()
            with self.store._connect() as conn:
                indexes = {row["name"]: row["unique"]
                           for row in conn.execute("PRAGMA index_list(token_usage)")}
                columns = [(row["name"], row["desc"]) for row in conn.execute(
                    "PRAGMA index_xinfo(token_usage_date_created)") if row["key"]]
            self.assertTrue({"token_usage_date_hour", "token_usage_date_created"} <= indexes.keys())
            self.assertEqual(indexes["token_usage_date_created"], 0)
            self.assertEqual(columns, [("local_date", 0), ("created_at", 1), ("id", 1)])
        self.store.path.unlink()
        self.assertEqual(self.assert_legacy_json()["calls"], 0)
        with self.store._connect() as conn:
            self.assertIn("token_usage_date_created",
                          {row["name"] for row in conn.execute("PRAGMA index_list(token_usage)")})

    def test_initialization_caches_both_indexes_and_reinitializes_after_delete(self):
        statements = []
        connect = sqlite3.connect

        def traced_connect(*args, **kwargs):
            conn = connect(*args, **kwargs)
            conn.set_trace_callback(statements.append)
            return conn

        with patch("fireflyccw.usage.sqlite3.connect", side_effect=traced_connect):
            self.insert([{}])
            self.store.month_summary(2026, 12)
            self.store.day_detail("2026-12-01")
            self.insert([{}])
            self.assertEqual(sum("CREATE INDEX" in sql for sql in statements), 2)
            self.assertEqual(sum("CREATE TABLE" in sql for sql in statements), 1)
            self.assertEqual(sum("PRAGMA journal_mode=WAL" in sql for sql in statements), 1)
            self.store.path.unlink()
            self.assertEqual(self.store.day_detail("2026-12-01")["calls"], 0)
            self.insert([{}])
            self.assertEqual(self.store.month_summary(2026, 12)["calls"], 1)
            self.assertEqual(sum("CREATE INDEX" in sql for sql in statements), 4)
            self.assertEqual(sum("CREATE TABLE" in sql for sql in statements), 2)
            self.assertEqual(sum("PRAGMA journal_mode=WAL" in sql for sql in statements), 2)

    def test_queries_share_one_snapshot_when_a_writer_commits_between_aggregates(self):
        self.insert([{}])
        expected = legacy_detail(self.store, "2026-12-01")
        original_connect = sqlite3.connect
        path = self.store.path
        writes = []

        class ConcurrentConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if sql.lstrip().upper().startswith("WITH") and not writes:
                    with original_connect(path) as writer:
                        writer.execute("""
                            INSERT INTO token_usage (
                                created_at,local_date,local_hour,mode,source,model,
                                input_tokens,output_tokens,total_tokens
                            ) VALUES ('2026-12-01T23:00:00','2026-12-01',23,
                                      'chat','model','new',1,2,3)
                        """)
                    writer.close()
                    writes.append(True)
                return super().execute(sql, parameters)

        with patch("fireflyccw.usage.sqlite3.connect",
                   side_effect=lambda *args, **kwargs: original_connect(
                       *args, **kwargs, factory=ConcurrentConnection)):
            self.assertEqual(self.store.day_detail("2026-12-01"), expected)
        self.assertEqual(writes, [True])
        self.assertEqual(self.assert_legacy_json()["calls"], 2)


if __name__ == "__main__":
    unittest.main()
