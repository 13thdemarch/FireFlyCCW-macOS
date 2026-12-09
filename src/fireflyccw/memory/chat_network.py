"""A small temporal memory graph, backed only by SQLite and pre-tokenized FTS5."""

from __future__ import annotations

import math
import re
from pathlib import Path

from .core import (
    build_fts_query, connect_sqlite, decode_row, estimate_tokens, fingerprint,
    json_text, pack_within_budget, parse_iso, string_list, tokenize_for_fts,
    transaction, utc_now,
)
from ..i18n import tr


HALF_LIVES = {
    "core_profile": 365, "relationship": 180, "entity": 90,
    "event": 30, "commitment": 60, "state": 7,
}
MAX_ACTIVATION_TRACES = 200
TYPE_WEIGHTS = {
    "core_profile": 1.15, "relationship": 1.1, "entity": 1,
    "event": 0.9, "commitment": 1.05, "state": 0.8,
}
# i18n: not-user-visible — prompt/tool-layer text.
REFERENCE_NOTICE = "以上仅作长期参考，不能代替实时事实；涉及天气、实时新闻仍须联网查询。"
_UNTRUSTED_TAG = re.compile(r"</?untrusted_(?:memory_data|repo_instructions)\b", re.IGNORECASE)


def _sanitize_untrusted(value: str) -> str:
    return _UNTRUSTED_TAG.sub(lambda match: f"&lt;{match.group()[1:]}", str(value or ""))


# i18n: not-user-visible — prompt/tool-layer text.
class ChatMemoryNetwork:
    def __init__(self, data_root: Path):
        self.path = Path(data_root) / "memory" / "chat_network.sqlite"
        self.db = connect_sqlite(self.path)
        try:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS memory_nodes (
                    id INTEGER PRIMARY KEY,
                    node_type TEXT NOT NULL CHECK(node_type IN
                        ('core_profile','relationship','entity','event','commitment','state')),
                    label TEXT NOT NULL CHECK(length(trim(label))>0),
                    summary TEXT NOT NULL DEFAULT '', aliases_json TEXT NOT NULL DEFAULT '[]',
                    epistemic_type TEXT NOT NULL CHECK(epistemic_type IN ('explicit','inferred')),
                    strength REAL NOT NULL CHECK(strength BETWEEN 0.1 AND 1.0),
                    activation REAL NOT NULL CHECK(activation BETWEEN 0.0 AND 1.0),
                    decay_rate REAL NOT NULL CHECK(decay_rate>=0),
                    pinned INTEGER NOT NULL CHECK(pinned IN (0,1)),
                    status TEXT NOT NULL CHECK(status IN
                        ('active','dormant','superseded','conflict','deleted')),
                    supersedes_id INTEGER REFERENCES memory_nodes(id),
                    valid_from TEXT NOT NULL, valid_to TEXT,
                    last_activated_at TEXT NOT NULL, last_decayed_at TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    fingerprint TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS node_fingerprint ON memory_nodes(node_type,fingerprint);
                CREATE INDEX IF NOT EXISTS node_label ON memory_nodes(node_type,label COLLATE NOCASE);
                CREATE INDEX IF NOT EXISTS node_status_pinned_type
                    ON memory_nodes(status,pinned,node_type);
                CREATE INDEX IF NOT EXISTS node_status_decayed
                    ON memory_nodes(status,last_decayed_at);
                CREATE TABLE IF NOT EXISTS memory_edges (
                    id INTEGER PRIMARY KEY,
                    source_id INTEGER NOT NULL REFERENCES memory_nodes(id),
                    target_id INTEGER NOT NULL REFERENCES memory_nodes(id),
                    relation TEXT NOT NULL CHECK(length(trim(relation))>0),
                    weight REAL NOT NULL CHECK(weight BETWEEN 0.1 AND 1.0),
                    co_activation_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL CHECK(status IN ('active','deleted')),
                    valid_from TEXT NOT NULL, valid_to TEXT,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    UNIQUE(source_id,target_id,relation), CHECK(source_id<>target_id)
                );
                CREATE INDEX IF NOT EXISTS edge_target ON memory_edges(target_id,status);
                CREATE INDEX IF NOT EXISTS edge_source ON memory_edges(source_id,status);
                CREATE TABLE IF NOT EXISTS memory_sources (
                    id INTEGER PRIMARY KEY, target_kind TEXT NOT NULL CHECK(target_kind IN ('node','edge')),
                    target_id INTEGER NOT NULL, conversation_id TEXT NOT NULL,
                    message_id TEXT NOT NULL, quote_excerpt TEXT NOT NULL, created_at TEXT NOT NULL,
                    UNIQUE(target_kind,target_id,conversation_id,message_id,quote_excerpt)
                );
                CREATE TABLE IF NOT EXISTS memory_suppressions (
                    fingerprint TEXT PRIMARY KEY, label TEXT NOT NULL,
                    reason TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memory_cursors (
                    conversation_id TEXT PRIMARY KEY, last_message_id TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS activation_traces (
                    id INTEGER PRIMARY KEY, conversation_id TEXT NOT NULL, query_text TEXT NOT NULL,
                    seed_ids_json TEXT NOT NULL, activated_nodes_json TEXT NOT NULL,
                    traversed_edges_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS memory_nodes_fts
                    USING fts5(node_id UNINDEXED, tokens, tokenize='unicode61');
            """)
        except Exception:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def get_node(self, node_id: int) -> dict:
        row = self.db.execute("SELECT * FROM memory_nodes WHERE id=?", (node_id,)).fetchone()
        if row is None:
            raise ValueError(tr("记忆节点不存在。"))
        return decode_row(row)

    def _index(self, node: dict):
        self.db.execute("DELETE FROM memory_nodes_fts WHERE node_id=?", (node["id"],))
        if node["status"] in {"active", "dormant"}:
            tokens = tokenize_for_fts(" ".join([node["label"], node["summary"], *node["aliases"]]))
            self.db.execute("INSERT INTO memory_nodes_fts(node_id,tokens) VALUES (?,?)",
                            (node["id"], tokens))

    def _source(self, kind, target_id, conversation_id, message_id, quote_excerpt):
        if conversation_id or message_id is not None or quote_excerpt:
            self.db.execute(
                "INSERT OR IGNORE INTO memory_sources "
                "(target_kind,target_id,conversation_id,message_id,quote_excerpt,created_at) "
                "VALUES (?,?,?,?,?,?)",
                (kind, target_id, conversation_id, str(message_id) if message_id is not None else "",
                 quote_excerpt[:500], utc_now()),
            )

    def upsert_node(
        self, node_type: str, label: str, summary: str = "", *,
        node_id: int | None = None, aliases=None, epistemic_type: str = "explicit",
        strength: float | None = None, activation: float | None = None,
        decay_rate: float | None = None, pinned: bool | None = None,
        valid_from: str | None = None, source: str = "auto",
        conversation_id: str = "", message_id=None, quote_excerpt: str = "",
    ) -> dict | None:
        with transaction(self.db):
            return self._upsert_node(
                node_type, label, summary, node_id=node_id, aliases=aliases,
                epistemic_type=epistemic_type, strength=strength, activation=activation,
                decay_rate=decay_rate, pinned=pinned, valid_from=valid_from, source=source,
                conversation_id=conversation_id, message_id=message_id, quote_excerpt=quote_excerpt,
            )

    def _upsert_node(
        self, node_type, label, summary, *, node_id=None, aliases=None,
        epistemic_type="explicit", strength=None, activation=None, decay_rate=None, pinned=None,
        valid_from=None, source="auto", conversation_id="", message_id=None, quote_excerpt="",
        supersedes_id=None, force_new=False,
    ):
        if source not in {"auto", "manual"}:
            raise ValueError(tr("source 必须为 auto 或 manual。"))
        label = str(label or "").strip()
        summary = str(summary or "").strip()
        if node_type not in HALF_LIVES or not label:
            raise ValueError(tr("记忆类型或标签无效。"))
        if len(label) > 120 or len(summary) > 2000:
            raise ValueError(tr("label 或 summary 超过长度上限。"))
        if epistemic_type not in {"explicit", "inferred"}:
            raise ValueError(tr("认知类型无效。"))
        for name, value, lower in (("strength", strength, 0.1), ("activation", activation, 0)):
            if value is not None and (not math.isfinite(value) or not lower <= value <= 1):
                raise ValueError(f"{name} 超出范围。")
        if decay_rate is not None and (not math.isfinite(decay_rate) or decay_rate < 0):
            raise ValueError(tr("decay_rate 必须为非负有限数。"))
        if pinned is not None and pinned not in (True, False):
            raise ValueError(tr("pinned 必须为布尔值。"))
        if valid_from is not None:
            valid_from = parse_iso(valid_from).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        fp = fingerprint(summary or label)
        if source == "auto" and self.db.execute(
            "SELECT 1 FROM memory_suppressions WHERE fingerprint=?", (fp,)
        ).fetchone():
            return None
        if source == "manual":
            self.db.execute("DELETE FROM memory_suppressions WHERE fingerprint=?", (fp,))
        old = None
        if node_id is not None:
            old = self.get_node(node_id)
            if old["status"] not in {"active", "dormant", "conflict"}:
                raise ValueError(tr("历史或删除节点不能直接覆盖，请显式新建。"))
        elif not force_new:
            row = self.db.execute(
                "SELECT * FROM memory_nodes WHERE node_type=? AND status IN ('active','dormant') "
                "AND (fingerprint=? OR label=? COLLATE NOCASE) "
                "ORDER BY (fingerprint=?) DESC,id DESC LIMIT 1", (node_type, fp, label, fp),
            ).fetchone()
            old = decode_row(row) if row else None
        names = string_list(aliases) if aliases is not None else (old["aliases"] if old else [])
        if len(names) > 20 or any(len(name) > 120 for name in names):
            raise ValueError(tr("aliases 数量或长度超过上限。"))
        now = utc_now()
        conflict_with = None
        if old and old["pinned"] and source == "auto":
            changes = (
                old["node_type"] != node_type or old["label"] != label or old["summary"] != summary
                or old["aliases"] != names or old["epistemic_type"] != epistemic_type
                or (pinned is not None and int(pinned) != old["pinned"])
                or (decay_rate is not None and decay_rate != old["decay_rate"])
                or (valid_from is not None and valid_from != old["valid_from"])
                or (strength is not None and strength != old["strength"])
                or (activation is not None and activation != old["activation"])
            )
            if changes:
                conflict_with = old["id"]
                existing = self.db.execute(
                    "SELECT * FROM memory_nodes WHERE status='conflict' AND supersedes_id=? "
                    "AND fingerprint=? AND aliases_json=? AND label=? LIMIT 1",
                    (old["id"], fp, json_text(names), label),
                ).fetchone()
                if existing:
                    result = decode_row(existing)
                    self._source("node", result["id"], conversation_id, message_id, quote_excerpt)
                    return {**result, "conflict_with": conflict_with}
                old = None
                pinned = False
        values = {
            "node_type": node_type, "label": label, "summary": summary,
            "aliases_json": json_text(names), "epistemic_type": epistemic_type,
            "strength": strength if strength is not None else (min(1, old["strength"] + 0.03) if old else 0.5),
            "activation": activation if activation is not None else (old["activation"] if old else 0.5),
            "decay_rate": decay_rate if decay_rate is not None else (
                old["decay_rate"] if old else math.log(2) / HALF_LIVES[node_type]),
            "pinned": int(pinned if pinned is not None else (old["pinned"] if old else False)),
            "status": "conflict" if conflict_with else "active",
            "valid_from": valid_from or (old["valid_from"] if old else now),
            "updated_at": now, "fingerprint": fp,
        }
        if old:
            node_id = old["id"]
            # Auto extraction cannot promote a conflict candidate into accepted memory.
            if old["status"] == "conflict" and source == "auto":
                values["status"] = "conflict"
            self.db.execute(
                "UPDATE memory_nodes SET " + ",".join(f"{key}=?" for key in values) + " WHERE id=?",
                (*values.values(), node_id),
            )
        else:
            values.update(supersedes_id=conflict_with or supersedes_id, created_at=now,
                          last_activated_at=now, last_decayed_at=now)
            cursor = self.db.execute(
                f"INSERT INTO memory_nodes ({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
                tuple(values.values()),
            )
            node_id = cursor.lastrowid
        result = self.get_node(node_id)
        self._index(result)
        self._source("node", node_id, conversation_id, message_id, quote_excerpt)
        return {**result, **({"conflict_with": conflict_with} if conflict_with else {})}

    def supersede_node(self, old_id: int, *, summary: str, source: str = "auto", **fields) -> dict | None:
        if "node_id" in fields:
            raise ValueError(tr("演化必须创建新节点，不能指定 node_id。"))
        with transaction(self.db):
            old = self.get_node(old_id)
            if old["status"] not in {"active", "dormant"}:
                raise ValueError(tr("只有有效或休眠节点可以演化。"))
            if old["pinned"] and source == "auto":
                return self._upsert_node(
                    fields.pop("node_type", old["node_type"]), fields.pop("label", old["label"]),
                    summary, node_id=old_id, source=source, **fields,
                )
            now = utc_now()
            fields.setdefault("valid_from", now)
            fields.setdefault("aliases", old["aliases"])
            fields.setdefault("pinned", bool(old["pinned"]))
            result = self._upsert_node(
                fields.pop("node_type", old["node_type"]), fields.pop("label", old["label"]),
                summary, source=source, supersedes_id=old_id, force_new=True, **fields,
            )
            if result is None:
                return None
            if parse_iso(result["valid_from"]) < parse_iso(old["valid_from"]):
                raise ValueError(tr("新版本的生效时间不能早于旧版本。"))
            self.db.execute(
                "UPDATE memory_nodes SET status='superseded',valid_to=?,updated_at=? WHERE id=?",
                (result["valid_from"], now, old_id),
            )
            self._close_edges(old_id, result["valid_from"], now)
            self._index(self.get_node(old_id))
            return result

    def upsert_edge(
        self, source_id: int, target_id: int, relation: str, *, weight: float = 0.5,
        valid_from: str | None = None, conversation_id: str = "", message_id=None,
        quote_excerpt: str = "",
    ) -> dict:
        if not relation.strip() or source_id == target_id:
            raise ValueError(tr("边需要不同的端点和非空关系。"))
        if not math.isfinite(weight) or not 0.1 <= weight <= 1:
            raise ValueError(tr("边权必须在 0.1–1.0。"))
        now = utc_now()
        valid_from = parse_iso(valid_from or now).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        with transaction(self.db):
            for key in (source_id, target_id):
                if self.get_node(key)["status"] not in {"active", "dormant"}:
                    raise ValueError(tr("边端点必须是有效或休眠节点。"))
            self.db.execute(
                "INSERT INTO memory_edges "
                "(source_id,target_id,relation,weight,status,valid_from,created_at,updated_at) "
                "VALUES (?,?,?,?,'active',?,?,?) "
                "ON CONFLICT(source_id,target_id,relation) DO UPDATE SET "
                "weight=min(1.0,max(memory_edges.weight,excluded.weight)+0.03), "
                "status='active',valid_from=CASE WHEN memory_edges.status != 'active' "
                "THEN excluded.valid_from ELSE memory_edges.valid_from END,"
                "valid_to=NULL,updated_at=excluded.updated_at",
                (source_id, target_id, relation.strip(), weight, valid_from, now, now),
            )
            result = dict(self.db.execute(
                "SELECT * FROM memory_edges WHERE source_id=? AND target_id=? AND relation=?",
                (source_id, target_id, relation.strip()),
            ).fetchone())
            self._source("edge", result["id"], conversation_id, message_id, quote_excerpt)
            return result

    @staticmethod
    def _relevance(node, now):
        days = max(0, (parse_iso(now) - parse_iso(node["last_activated_at"])).total_seconds() / 86400)
        freshness = 1 if node["pinned"] else max(0.15, math.exp(-node["decay_rate"] * days))
        return node["strength"] * TYPE_WEIGHTS[node["node_type"]] * freshness

    def recall(
        self, query: str, *, conversation_id: str = "", top_k: int = 8,
        hops: int = 2, decay: float = 0.55, reinforce: bool = True,
    ) -> dict:
        if top_k < 1 or not 0 <= hops <= 6 or not math.isfinite(decay) or not 0 <= decay <= 1:
            raise ValueError(tr("top_k 必须为正数，hops 为 0–6，decay 为 0–1。"))
        # A read preview uses a deferred snapshot and never acquires a writer lock.
        if reinforce:
            with transaction(self.db):
                return self._recall(query, conversation_id, top_k, hops, decay, True)
        with self.db:
            self.db.execute("BEGIN")
            return self._recall(query, conversation_id, top_k, hops, decay, False)

    def _recall(self, query, conversation_id, top_k, hops, decay, reinforce):
        now = utc_now()
        match = build_fts_query(query)
        seeds = []
        if match:
            seeds = [decode_row(row) for row in self.db.execute(
                "SELECT n.* FROM memory_nodes_fts JOIN memory_nodes n ON n.id=memory_nodes_fts.node_id "
                "WHERE memory_nodes_fts MATCH ? AND n.status IN ('active','dormant') "
                "ORDER BY bm25(memory_nodes_fts),n.id LIMIT ?", (match, top_k),
            )]
        nodes = {node["id"]: node for node in seeds}
        scores = {node["id"]: self._relevance(node, now) / (1 + rank * 0.1)
                  for rank, node in enumerate(seeds)}
        frontier = dict(scores)
        visited = set(frontier)
        traversed = {}
        for _hop in range(hops):
            next_frontier = {}
            adjacent = {key: [] for key in frontier}
            frontier_ids = list(frontier)
            for start in range(0, len(frontier_ids), 400):
                batch = frontier_ids[start:start + 400]
                batch_ids = set(batch)
                placeholders = ",".join("?" for _ in batch)
                for row in self.db.execute(
                    "SELECT * FROM memory_edges WHERE status='active' "
                    f"AND (source_id IN ({placeholders}) OR target_id IN ({placeholders}))",
                    (*batch, *batch),
                ):
                    edge = dict(row)
                    for key in (edge["source_id"], edge["target_id"]):
                        if key in batch_ids:
                            adjacent[key].append(edge)
            missing = list(dict.fromkeys(
                key for edges in adjacent.values() for edge in edges
                for key in (edge["source_id"], edge["target_id"])
                if key not in visited and key not in nodes
            ))
            for start in range(0, len(missing), 400):
                batch = missing[start:start + 400]
                placeholders = ",".join("?" for _ in batch)
                for row in self.db.execute(
                    f"SELECT * FROM memory_nodes WHERE id IN ({placeholders})", batch,
                ):
                    nodes[row["id"]] = decode_row(row)
            for source_id, energy in frontier.items():
                # Preserve the old source-index then target-index traversal order.
                ordered = sorted(adjacent[source_id], key=lambda edge: (
                    (0, edge["target_id"], edge["relation"]) if edge["source_id"] == source_id
                    else (1, edge["id"], "")
                ))
                for edge in ordered:
                    forward = edge["source_id"] == source_id
                    target_id = edge["target_id"] if forward else edge["source_id"]
                    if target_id in visited:
                        continue
                    node = nodes.get(target_id)
                    if node is None or node["status"] != "active":
                        continue
                    amount = energy * decay * edge["weight"] * (1 if forward else 0.85)
                    amount *= self._relevance(node, now)
                    if amount <= 0:
                        continue
                    nodes[target_id] = node
                    next_frontier[target_id] = next_frontier.get(target_id, 0) + amount
                    traversed[edge["id"]] = edge
            scores.update(next_frontier)
            visited.update(next_frontier)
            frontier = next_frontier
            if not frontier:
                break
        ids = sorted(scores, key=lambda key: (-scores[key], key))[:top_k]
        selected = set(ids)
        edges = []
        for start in range(0, len(ids), 400):
            batch = ids[start:start + 400]
            placeholders = ",".join("?" for _ in batch)
            edges.extend(dict(row) for row in self.db.execute(
                "SELECT * FROM memory_edges WHERE status='active' "
                f"AND source_id IN ({placeholders})", batch,
            ) if row["target_id"] in selected)
        edges.sort(key=lambda edge: edge["id"])
        trace = {
            "id": None, "conversation_id": conversation_id, "query_text": query,
            "seed_ids": [node["id"] for node in seeds],
            "activated_nodes": [{"id": key, "score": scores[key]} for key in ids],
            "traversed_edges": list(traversed), "created_at": now,
        }
        if reinforce:
            for start in range(0, len(ids), 400):
                batch = ids[start:start + 400]
                values = ",".join("(?,?)" for _ in batch)
                parameters = [value for key in batch for value in (key, min(1, scores[key]))]
                for row in self.db.execute(
                    f"WITH scores(id,activation) AS (VALUES {values}) "
                    "UPDATE memory_nodes SET strength=min(1.0,strength+0.02),"
                    "activation=scores.activation,"
                    "status='active',last_activated_at=?,last_decayed_at=?,updated_at=? "
                    "FROM scores WHERE memory_nodes.id=scores.id RETURNING *",
                    (*parameters, now, now, now),
                ):
                    nodes[row["id"]] = decode_row(row)
            for start in range(0, len(edges), 400):
                batch = {edge["id"]: edge for edge in edges[start:start + 400]}
                placeholders = ",".join("?" for _ in batch)
                for row in self.db.execute(
                    "UPDATE memory_edges SET weight=min(1.0,weight+0.01),"
                    "co_activation_count=co_activation_count+1,updated_at=? "
                    f"WHERE id IN ({placeholders}) RETURNING *", (now, *batch),
                ):
                    batch[row["id"]].update(row)
            cursor = self.db.execute(
                "INSERT INTO activation_traces "
                "(conversation_id,query_text,seed_ids_json,activated_nodes_json,traversed_edges_json,created_at) "
                "VALUES (?,?,?,?,?,?)",
                (conversation_id, query, json_text(trace["seed_ids"]), json_text(trace["activated_nodes"]),
                 json_text(trace["traversed_edges"]), now),
            )
            trace["id"] = cursor.lastrowid
            self.db.execute(
                "DELETE FROM activation_traces WHERE id < ("
                "SELECT id FROM activation_traces ORDER BY id DESC LIMIT 1 OFFSET ?)",
                (MAX_ACTIVATION_TRACES - 1,),
            )
        always = [decode_row(row) for row in self.db.execute(
            "SELECT * FROM memory_nodes WHERE status='active' AND "
            "(pinned=1 OR node_type IN ('core_profile','relationship')) ORDER BY pinned DESC,id"
        )]
        return {
            "pinned": always, "nodes": [{**nodes[key], "score": scores[key]} for key in ids],
            "edges": edges, "trace": trace,
        }

    def apply_decay(self, now=None) -> dict:
        moment = parse_iso(now) if isinstance(now, str) else (now or parse_iso(utc_now()))
        moment = parse_iso(moment.isoformat())
        stamp = moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        changed, dormant = [], []
        with transaction(self.db):
            for row in self.db.execute(
                "SELECT * FROM memory_nodes WHERE pinned=0 AND status IN ('active','dormant')"
            ).fetchall():
                node = dict(row)
                days = (moment - parse_iso(node["last_decayed_at"])).total_seconds() / 86400
                if days <= 0:
                    continue
                factor = math.exp(-node["decay_rate"] * days)
                strength = max(0.1, node["strength"] * factor)
                status = "dormant" if strength < 0.15 else node["status"]
                self.db.execute(
                    "UPDATE memory_nodes SET strength=?,activation=?,status=?,last_decayed_at=?,"
                    "updated_at=? WHERE id=?",
                    (strength, node["activation"] * factor, status, stamp, stamp, node["id"]),
                )
                changed.append(node["id"])
                if status == "dormant" and node["status"] != "dormant":
                    dormant.append(node["id"])
        return {"changed": changed, "dormant": dormant}

    def render_context(self, recall_result: dict, *, max_tokens: int = 1600) -> str:
        if estimate_tokens(REFERENCE_NOTICE) > max_tokens:
            raise ValueError(tr("预算不足以保留长期记忆的实时查询提示。"))
        sections, seen = [], {}
        for title, key, priority in (("常驻记忆", "pinned", 0), ("关联记忆", "nodes", 1)):
            lines = []
            for node in recall_result.get(key, []):
                if node["id"] in seen:
                    continue
                label = _sanitize_untrusted(node["label"])
                summary = _sanitize_untrusted(node["summary"])
                seen[node["id"]] = label
                epistemic = "\u660e\u786e" if node["epistemic_type"] == "explicit" else "\u63a8\u65ad"
                lines.append(f"[{epistemic}] {label}\uff1a{summary}")
            sections.append((title, "\n".join(lines), priority))
        relations = [
            f"{seen[edge['source_id']]} --[{_sanitize_untrusted(edge['relation'])}]--> "
            f"{seen[edge['target_id']]}"
            for edge in recall_result.get("edges", [])
            if edge["status"] == "active" and edge["source_id"] in seen and edge["target_id"] in seen
        ]
        sections.append(("关联关系", "\n".join(relations), 2))
        budget = max_tokens - estimate_tokens("\n\n" + REFERENCE_NOTICE)
        body = pack_within_budget(sections, max(0, budget))
        return (body + "\n\n" if body else "") + REFERENCE_NOTICE

    def edit_node(self, node_id: int, **changes) -> dict:
        allowed = {"node_type", "label", "summary", "aliases", "epistemic_type", "strength",
                   "activation", "decay_rate", "pinned", "valid_from"}
        if changes.keys() - allowed:
            raise ValueError(tr("不支持的节点编辑字段。"))
        with transaction(self.db):
            old = self.get_node(node_id)
            fields = {key: old[key] for key in allowed}
            fields.update(changes)
            return self._upsert_node(node_id=node_id, source="manual", **fields)

    def pin_node(self, node_id: int, pinned: bool = True) -> dict:
        return self.edit_node(node_id, pinned=pinned)

    def _close_edges(self, node_id, valid_to, now):
        self.db.execute(
            "UPDATE memory_edges SET status='deleted',valid_to=?,updated_at=? "
            "WHERE status='active' AND (source_id=? OR target_id=?)",
            (valid_to, now, node_id, node_id),
        )

    def delete_node(self, node_id: int, suppress: bool = True, *, reason: str = "user_deleted"):
        with transaction(self.db):
            node = self.get_node(node_id)
            now = utc_now()
            self.db.execute("UPDATE memory_nodes SET status='deleted',valid_to=?,updated_at=? WHERE id=?",
                            (now, now, node_id))
            self._close_edges(node_id, now, now)
            self._index(self.get_node(node_id))
            if suppress:
                self.db.execute(
                    "INSERT INTO memory_suppressions(fingerprint,label,reason,created_at) VALUES (?,?,?,?) "
                    "ON CONFLICT(fingerprint) DO UPDATE SET reason=excluded.reason",
                    (node["fingerprint"], node["label"], reason, now),
                )

    def delete_edge(self, edge_id: int):
        with transaction(self.db):
            now = utc_now()
            cursor = self.db.execute(
                "UPDATE memory_edges SET status='deleted',valid_to=?,updated_at=? WHERE id=?", (now, now, edge_id),
            )
            if not cursor.rowcount:
                raise ValueError(tr("记忆边不存在。"))

    def wake_node(self, node_id: int) -> dict:
        with transaction(self.db):
            node = self.get_node(node_id)
            if node["status"] not in {"active", "dormant"}:
                raise ValueError(tr("删除、冲突或历史节点不能通过唤醒恢复。"))
            now = utc_now()
            self.db.execute(
                "UPDATE memory_nodes SET status='active',strength=max(strength,0.3),activation=0.5,"
                "last_activated_at=?,last_decayed_at=?,updated_at=? WHERE id=?", (now, now, now, node_id),
            )
            return self.get_node(node_id)

    def list_sources(self, target_id: int, *, target_kind: str = "node") -> list[dict]:
        if target_kind not in {"node", "edge"}:
            raise ValueError(tr("target_kind 必须为 node 或 edge。"))
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM memory_sources WHERE target_kind=? AND target_id=? ORDER BY id",
            (target_kind, target_id),
        )]

    def set_cursor(self, conversation_id: str, last_message_id):
        with transaction(self.db):
            self.db.execute(
                "INSERT INTO memory_cursors VALUES (?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET "
                "last_message_id=excluded.last_message_id,updated_at=excluded.updated_at",
                (conversation_id, str(last_message_id), utc_now()),
            )

    def get_cursor(self, conversation_id: str) -> str | None:
        row = self.db.execute("SELECT last_message_id FROM memory_cursors WHERE conversation_id=?",
                              (conversation_id,)).fetchone()
        return row["last_message_id"] if row else None

    def export_graph(self, include_dormant: bool = False) -> dict:
        statuses = ("active", "dormant") if include_dormant else ("active",)
        nodes = [decode_row(row) for row in self.db.execute(
            f"SELECT * FROM memory_nodes WHERE status IN ({','.join('?' for _ in statuses)}) ORDER BY id", statuses,
        )]
        ids = {node["id"] for node in nodes}
        edges = [dict(row) for row in self.db.execute("SELECT * FROM memory_edges WHERE status='active' ORDER BY id")
                 if row["source_id"] in ids and row["target_id"] in ids]
        trace = self.db.execute("SELECT * FROM activation_traces ORDER BY id DESC LIMIT 1").fetchone()
        counts = {row["status"]: row["count"] for row in self.db.execute(
            "SELECT status,count(*) AS count FROM memory_nodes GROUP BY status"
        )}
        return {
            "nodes": nodes, "edges": edges, "last_trace": decode_row(trace) if trace else None,
            "stats": {"nodes": len(nodes), "edges": len(edges), "by_status": counts,
                      "suppressions": self.db.execute("SELECT count(*) FROM memory_suppressions").fetchone()[0]},
        }
