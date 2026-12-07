"""Package A: bounded recall SQL and request-local rendering caches."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from langchain.agents.middleware import ModelRequest
from langchain_core.messages import HumanMessage, SystemMessage

from fireflyccw.memory import chat_network, middleware as memory_middleware
from fireflyccw.memory.chat_network import ChatMemoryNetwork, REFERENCE_NOTICE
from fireflyccw.memory.core import decode_row
from fireflyccw.memory.middleware import ChatMemoryMiddleware, WritingMemoryMiddleware
from fireflyccw.memory.writing_ledger import WritingMemoryLedger, open_writing_ledger
from fireflyccw.smoke import OfflineModel


def _request(text="seed", user_id="u1"):
    return ModelRequest(
        model=OfflineModel(), messages=[HumanMessage(content=text, id=user_id)],
        system_message=SystemMessage(content="base"),
    )


def _application_sql(statements):
    return [sql for sql in statements if not sql.lstrip().startswith("--")]


class MemoryPerformanceTests(unittest.TestCase):
    def _assert_approx(self, actual, expected, rel=1e-6, abs_tol=1e-12):
        self.assertTrue(
            math.isclose(actual, expected, rel_tol=rel, abs_tol=abs_tol),
            f"{actual!r} != approx({expected!r})",
        )

    def _make_cached_memory(self, root: Path, kind: str):
        if kind == "chat":
            factory = lambda: ChatMemoryNetwork(root)
            middleware = ChatMemoryMiddleware(root, "conversation")
            factory_name, render_owner, render_name = "ChatMemoryNetwork", ChatMemoryNetwork, "recall"
        else:
            factory = lambda: open_writing_ledger(root, "paper")
            middleware = WritingMemoryMiddleware(root, "paper")
            factory_name, render_owner, render_name = "open_writing_ledger", memory_middleware, "render_writing_brief"
        with factory() as store:
            path = store.path

        def write(text):
            with factory() as store:
                if kind == "chat":
                    store.upsert_node("core_profile", "seed", text, source="manual")
                else:
                    store.update_charter(core_thesis=text)

        return kind, middleware, factory, factory_name, render_owner, render_name, path, write

    def test_recall_preserves_ranking_weights_traversal_and_render(self):
        stamp = "2026-12-02T00:00:00.000Z"
        with tempfile.TemporaryDirectory() as tmp, patch.object(chat_network, "utc_now", lambda: stamp):
            with ChatMemoryNetwork(Path(tmp)) as network:
                a = network.upsert_node("event", "seed a", strength=0.5, decay_rate=0)
                b = network.upsert_node("state", "seed b", strength=1, decay_rate=0)
                c = network.upsert_node("entity", "neighbor c", strength=0.8, decay_rate=0)
                d = network.upsert_node("relationship", "neighbor d", strength=0.2, decay_rate=0)
                leaf = network.upsert_node("event", "leaf", strength=0.4, decay_rate=0)
                dormant = network.upsert_node("event", "dormant", decay_rate=0)
                for source, target in ((c, a), (a, d), (a, c), (b, c), (c, leaf), (dormant, a)):
                    network.upsert_edge(source["id"], target["id"], "link")
                with network.db:
                    network.db.execute("UPDATE memory_nodes SET status='dormant' WHERE id=?", (dormant["id"],))
                before = network.db.total_changes
                result = network.recall("seed", reinforce=False)
                self.assertEqual(network.db.total_changes, before)
                self.assertEqual(list(result), ["pinned", "nodes", "edges", "trace"])
                self.assertEqual(result["trace"]["seed_ids"], [1, 2])
                self.assertEqual(result["trace"]["traversed_edges"], [3, 2, 1, 4, 5])
                self.assertEqual(result["trace"]["created_at"], stamp)
                expected_scores = [(2, 0.8 / 1.1), (1, 0.45), (3, 0.34315), (5, 0.03397185), (4, 0.027225)]
                self.assertEqual([item["id"] for item in result["trace"]["activated_nodes"]], [i for i, _ in expected_scores])
                for item, (_, expected) in zip(result["trace"]["activated_nodes"], expected_scores):
                    self._assert_approx(item["score"], expected)
                self.assertEqual([n["id"] for n in result["nodes"]], [2, 1, 3, 5, 4])
                self.assertEqual(result["pinned"], [d])
                self.assertEqual([e["id"] for e in result["edges"]], [1, 2, 3, 4, 5])
                self.assertEqual(network.render_context(result), (
                    "【常驻记忆】\n[明确] neighbor d：\n\n"
                    "【关联记忆】\n[明确] seed b：\n[明确] seed a：\n[明确] neighbor c：\n[明确] leaf：\n\n"
                    "【关联关系】\nneighbor c --[link]--> seed a\nseed a --[link]--> neighbor d\n"
                    "seed a --[link]--> neighbor c\nseed b --[link]--> neighbor c\nneighbor c --[link]--> leaf\n\n"
                    + REFERENCE_NOTICE
                ))
                reinforced = network.recall("seed")
                self.assertEqual(reinforced["trace"]["activated_nodes"], result["trace"]["activated_nodes"])
                for old, node in zip(result["nodes"], reinforced["nodes"]):
                    self._assert_approx(node["strength"], min(1, old["strength"] + 0.02))
                    self._assert_approx(node["activation"], min(1, node["score"]))
                    self.assertEqual(node["last_activated_at"], stamp)
                    self.assertEqual(node["last_decayed_at"], stamp)
                    self.assertEqual(node["updated_at"], stamp)
                    self.assertEqual(node, {**network.get_node(node["id"]), "score": node["score"]})
                for edge in reinforced["edges"]:
                    self._assert_approx(edge["weight"], 0.51)
                    self.assertEqual(edge["co_activation_count"], 1)
                    self.assertEqual(edge, dict(network.db.execute("SELECT * FROM memory_edges WHERE id=?", (edge["id"],)).fetchone()))
                self.assertEqual(decode_row(network.db.execute("SELECT * FROM activation_traces").fetchone()), reinforced["trace"])

    def test_recall_batches_all_in_lists_and_eliminates_per_node_sql(self):
        for reinforce in (False, True):
            with self.subTest(reinforce=reinforce), tempfile.TemporaryDirectory() as tmp:
                with ChatMemoryNetwork(Path(tmp)) as network:
                    seed = network.upsert_node("event", "seed", decay_rate=0)
                    for i in range(805):
                        node = network.upsert_node("event", f"neighbor {i}", decay_rate=0)
                        network.upsert_edge(seed["id"], node["id"], "link")
                    network.db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
                    statements = []
                    network.db.set_trace_callback(statements.append)
                    result = network.recall("seed", top_k=806, hops=2, reinforce=reinforce)
                    network.db.set_trace_callback(None)
                    self.assertEqual(len(result["nodes"]), 806)
                    self.assertEqual(len(result["edges"]), 805)
                    self.assertEqual([node["id"] for node in result["nodes"]], list(range(1, 807)))
                    self.assertEqual(result["trace"]["traversed_edges"], list(range(1, 806)))
                    sql = _application_sql(statements)
                    self.assertLessEqual(len(sql), 24 if reinforce else 17, sql)
                    self.assertFalse(any(re.search(r"SELECT \* FROM memory_nodes WHERE id\s*=", item) for item in sql))
                    lists = [values for item in sql for values in re.findall(r"\bIN \(([\d,\s]+)\)", item)]
                    self.assertTrue(lists)
                    self.assertEqual(max(len(values.split(",")) for values in lists), 400)
                    if reinforce:
                        for node in result["nodes"]:
                            self._assert_approx(node["strength"], 0.52)
                        self.assertTrue(all(edge["co_activation_count"] == 1 for edge in result["edges"]))

    def test_same_turn_cache_skips_open_recall_brief_and_preserves_request(self):
        for kind in ("chat", "writing"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                _, middleware, factory, factory_name, owner, render_name, _, write = self._make_cached_memory(Path(tmp), kind)
                write("original")
                incoming = _request()
                original = getattr(owner, render_name)
                with factory(), patch.object(memory_middleware, factory_name, wraps=getattr(memory_middleware, factory_name)) as opened:
                    with patch.object(owner, render_name, autospec=True, side_effect=original) as rendered:
                        first = middleware.wrap_model_call(incoming, lambda value: value)
                        second = middleware.wrap_model_call(incoming, lambda value: value)

                        async def handler(value):
                            return value

                        third = asyncio.run(middleware.awrap_model_call(incoming, handler))
                        self.assertEqual(opened.call_count, 1)
                        self.assertEqual(rendered.call_count, 1)
                self.assertIn("original", first.system_message.content)
                self.assertEqual(first.system_message.content, second.system_message.content)
                self.assertEqual(first.system_message.content, third.system_message.content)
                self.assertIs(first.messages, incoming.messages)
                self.assertIs(second.messages, incoming.messages)
                self.assertIs(third.messages, incoming.messages)
                self.assertEqual(incoming.system_message.content, "base")
                if kind == "chat":
                    with factory() as network:
                        self.assertEqual(network.db.execute("SELECT count(*) FROM activation_traces").fetchone()[0], 1)

    def test_empty_result_is_cached_but_write_invalidates(self):
        for kind in ("chat", "writing"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                _, middleware, factory, factory_name, _, _, _, write = self._make_cached_memory(Path(tmp), kind)
                incoming = _request()
                with factory(), patch.object(memory_middleware, factory_name, wraps=getattr(memory_middleware, factory_name)) as opened:
                    self.assertIs(middleware._request(incoming), incoming)
                    self.assertIs(middleware._request(incoming), incoming)
                    self.assertEqual(opened.call_count, 1)
                    write("new content")
                    self.assertIn("new content", middleware._request(incoming).system_message.content)
                    self.assertEqual(opened.call_count, 2)

    def test_cache_key_includes_user_query_and_budget(self):
        for kind in ("chat", "writing"):
            for field in ("id", "query", "budget"):
                with self.subTest(kind=kind, field=field), tempfile.TemporaryDirectory() as tmp:
                    _, middleware, factory, factory_name, _, _, _, write = self._make_cached_memory(Path(tmp), kind)
                    write("original")
                    incoming = _request()
                    with patch.object(memory_middleware, factory_name, wraps=getattr(memory_middleware, factory_name)) as opened:
                        middleware._request(incoming)
                        if field == "id":
                            changed = _request(user_id="u2")
                        elif field == "query":
                            changed = _request(text="seed changed")
                        else:
                            middleware.max_tokens += 100
                            changed = incoming
                        middleware._request(changed)
                        self.assertEqual(opened.call_count, 2)
                    if kind == "chat":
                        with factory() as network:
                            self.assertEqual(
                                network.db.execute("SELECT count(*) FROM activation_traces").fetchone()[0],
                                1 if field == "budget" else 2,
                            )

    def test_external_wal_commit_invalidates_without_reinforcing_same_turn(self):
        for kind in ("chat", "writing"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                _, middleware, factory, factory_name, _, _, path, write = self._make_cached_memory(Path(tmp), kind)
                write("original")
                incoming = _request()
                with factory() as writer:
                    writer.db.execute("PRAGMA wal_autocheckpoint=0")
                    with patch.object(memory_middleware, factory_name, wraps=getattr(memory_middleware, factory_name)) as opened:
                        middleware._request(incoming)
                        db_stat = path.stat()
                        with writer.db:
                            if kind == "chat":
                                writer.db.execute("UPDATE memory_nodes SET summary='external'")
                            else:
                                writer.db.execute("UPDATE writing_charter SET core_thesis='external'")
                        self.assertEqual(path.stat().st_mtime_ns, db_stat.st_mtime_ns)
                        self.assertEqual(path.stat().st_size, db_stat.st_size)
                        self.assertIn("external", middleware._request(incoming).system_message.content)
                        self.assertEqual(opened.call_count, 2)
                        self.assertIn("external", middleware._request(incoming).system_message.content)
                        self.assertEqual(opened.call_count, 2)
                    if kind == "chat":
                        self.assertEqual(writer.db.execute("SELECT count(*) FROM activation_traces").fetchone()[0], 1)
                        self._assert_approx(writer.get_node(1)["strength"], 0.52)

    def test_closed_database_write_and_replacement_invalidate(self):
        for kind in ("chat", "writing"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, middleware, _, factory_name, _, _, path, write = self._make_cached_memory(root, kind)
                write("original")
                incoming = _request()
                middleware._request(incoming)
                write("modified")
                self.assertIn("modified", middleware._request(incoming).system_message.content)
                stat = path.stat()
                replacement = root / "replacement.sqlite"
                with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(replacement)) as target:
                    source.backup(target)
                os.utime(replacement, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                os.replace(replacement, path)
                with patch.object(memory_middleware, factory_name, wraps=getattr(memory_middleware, factory_name)) as opened:
                    middleware._request(incoming)
                    self.assertEqual(opened.call_count, 1)

    def test_cache_does_not_leak_across_database_roots_or_instances(self):
        for kind in ("chat", "writing"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, middleware, _, _, _, _, _, write = self._make_cached_memory(root, kind)
                write("first root")
                incoming = _request()
                middleware._request(incoming)
                other = root / "other"
                if kind == "chat":
                    with ChatMemoryNetwork(other) as store:
                        store.upsert_node("core_profile", "seed", "other root")
                    second = ChatMemoryMiddleware(root, "conversation")
                else:
                    with open_writing_ledger(other, "paper") as store:
                        store.update_charter(core_thesis="other root")
                    second = WritingMemoryMiddleware(root, "paper")
                self.assertIn("first root", second._request(incoming).system_message.content)
                middleware.data_root = other
                self.assertIn("other root", middleware._request(incoming).system_message.content)

    def test_failed_render_is_retried(self):
        for kind in ("chat", "writing"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                _, middleware, _, _, owner, render_name, _, write = self._make_cached_memory(Path(tmp), kind)
                write("original")
                incoming = _request()
                with patch.object(owner, render_name, side_effect=RuntimeError("temporary failure")):
                    self.assertIs(middleware._request(incoming), incoming)
                self.assertIn("original", middleware._request(incoming).system_message.content)

    def test_write_during_render_does_not_cache_stale_text(self):
        for kind in ("chat", "writing"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                _, middleware, _, _, owner, render_name, _, write = self._make_cached_memory(Path(tmp), kind)
                write("original")
                if kind == "chat":
                    owner, render_name = ChatMemoryNetwork, "render_context"
                original = getattr(owner, render_name)

                def racing_render(*args, **kwargs):
                    text = original(*args, **kwargs)
                    write("concurrent")
                    return text

                incoming = _request()
                with patch.object(owner, render_name, autospec=True, side_effect=racing_render):
                    self.assertIn("original", middleware._request(incoming).system_message.content)
                self.assertIn("concurrent", middleware._request(incoming).system_message.content)

    def test_writing_cache_is_project_scoped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for project in ("first", "second"):
                with open_writing_ledger(root, project) as ledger:
                    ledger.update_charter(core_thesis=project)
            middleware = WritingMemoryMiddleware(root, "first")
            incoming = _request()
            self.assertIn("first", middleware._request(incoming).system_message.content)
            middleware.project_id = "second"
            self.assertIn("second", middleware._request(incoming).system_message.content)

    def test_reinforcement_batches_rollback_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            with ChatMemoryNetwork(Path(tmp)) as network:
                a = network.upsert_node("event", "seed a")
                b = network.upsert_node("event", "seed b")
                edge = network.upsert_edge(a["id"], b["id"], "link")
                network.db.execute(
                    "CREATE TEMP TRIGGER fail_trace BEFORE INSERT ON activation_traces "
                    "BEGIN SELECT RAISE(ABORT,'trace failure'); END"
                )
                with self.assertRaisesRegex(sqlite3.IntegrityError, "trace failure"):
                    network.recall("seed")
                self.assertEqual(network.get_node(a["id"]), a)
                self.assertEqual(network.get_node(b["id"]), b)
                self.assertEqual(dict(network.db.execute("SELECT * FROM memory_edges").fetchone()), edge)
                self.assertEqual(network.db.execute("SELECT count(*) FROM activation_traces").fetchone()[0], 0)

    def test_close_window_external_commit_never_labels_stale_text_with_new_state(self):
        for kind in ("chat", "writing"):
            for timing in ("before_close", "after_close"):
                with self.subTest(kind=kind, timing=timing), tempfile.TemporaryDirectory() as tmp:
                    _, middleware, factory, _, _, _, path, write = self._make_cached_memory(Path(tmp), kind)
                    write("original")
                    owner = ChatMemoryNetwork if kind == "chat" else WritingMemoryLedger
                    close = owner.close
                    fired = False

                    def external_commit():
                        with closing(sqlite3.connect(path)) as db, db:
                            db.execute(
                                "UPDATE memory_nodes SET summary='close window'" if kind == "chat"
                                else "UPDATE writing_charter SET core_thesis='close window'"
                            )

                    with ThreadPoolExecutor(max_workers=1) as executor:
                        def racing_close(store):
                            nonlocal fired
                            if fired:
                                return close(store)
                            fired = True
                            if timing == "before_close":
                                executor.submit(external_commit).result(timeout=5)
                            close(store)
                            if timing == "after_close":
                                executor.submit(external_commit).result(timeout=5)

                        incoming = _request()
                        with patch.object(owner, "close", racing_close):
                            self.assertIn("original", middleware._request(incoming).system_message.content)
                        self.assertTrue(fired)
                        self.assertIsNone(middleware._render_key)
                        self.assertIn("close window", middleware._request(incoming).system_message.content)
                        self.assertIn("close window", middleware._request(incoming).system_message.content)
                    if kind == "chat":
                        with factory() as network:
                            self.assertEqual(network.db.execute("SELECT count(*) FROM activation_traces").fetchone()[0], 1)
                            self._assert_approx(network.get_node(1)["strength"], 0.52)

    def test_own_checkpoint_requires_one_confirmation_then_caches(self):
        for kind in ("chat", "writing"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                _, middleware, factory, factory_name, _, _, _, write = self._make_cached_memory(Path(tmp), kind)
                write("original")
                incoming = _request()
                with patch.object(memory_middleware, factory_name, wraps=getattr(memory_middleware, factory_name)) as opened:
                    first = middleware._request(incoming)
                    self.assertEqual(middleware._render_key is None, kind == "chat")
                    second = middleware._request(incoming)
                    self.assertIsNotNone(middleware._render_key)
                    third = middleware._request(incoming)
                    self.assertEqual(first.system_message.content, second.system_message.content)
                    self.assertEqual(first.system_message.content, third.system_message.content)
                    self.assertEqual(opened.call_count, 2 if kind == "chat" else 1)
                if kind == "chat":
                    with factory() as network:
                        self.assertEqual(network.db.execute("SELECT count(*) FROM activation_traces").fetchone()[0], 1)
                        self._assert_approx(network.get_node(1)["strength"], 0.52)


if __name__ == "__main__":
    unittest.main()
