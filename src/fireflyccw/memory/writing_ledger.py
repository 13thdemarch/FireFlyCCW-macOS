"""Per-project writing guardrails; this database never stores manuscript bodies."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .core import (
    build_fts_query, connect_sqlite, decode_row, estimate_tokens, fingerprint,
    json_text, pack_within_budget, string_list, tokenize_for_fts, transaction, utc_now,
)
from ..i18n import tr


class CharterLockedError(PermissionError):
    """An agent cannot silently change a user-locked writing direction."""


# i18n: not-user-visible — prompt/tool-layer text.
class WritingMemoryLedger:
    def __init__(self, project_dir: Path):
        self.project_dir = Path(project_dir)
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.project_dir / "writing_memory.sqlite"
        self.db = connect_sqlite(self.path)
        try:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS writing_charter (
                    id INTEGER PRIMARY KEY CHECK(id=1),
                    core_thesis TEXT NOT NULL DEFAULT '', doc_type TEXT NOT NULL DEFAULT '',
                    scope_in_json TEXT NOT NULL DEFAULT '[]', scope_out_json TEXT NOT NULL DEFAULT '[]',
                    audience_tone TEXT NOT NULL DEFAULT '', locked_rules_json TEXT NOT NULL DEFAULT '[]',
                    locked INTEGER NOT NULL DEFAULT 0 CHECK(locked IN (0,1)),
                    version INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS charter_history (
                    id INTEGER PRIMARY KEY, charter_json TEXT NOT NULL, actor TEXT NOT NULL,
                    reason TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS outline_sections (
                    section_key TEXT PRIMARY KEY, order_index INTEGER NOT NULL, title TEXT NOT NULL,
                    required_points_json TEXT NOT NULL DEFAULT '[]',
                    planned_evidence_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'planned' CHECK(status IN
                        ('planned','drafting','drafted','needs_revision','done')),
                    doc_path TEXT NOT NULL DEFAULT '', doc_anchor TEXT NOT NULL DEFAULT '',
                    doc_hash TEXT NOT NULL DEFAULT '', written_summary TEXT NOT NULL DEFAULT '',
                    needs_verify INTEGER NOT NULL DEFAULT 0 CHECK(needs_verify IN (0,1)),
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS open_gaps (
                    id INTEGER PRIMARY KEY, section_key TEXT NOT NULL, gap_type TEXT NOT NULL CHECK(gap_type IN
                        ('data','citation','method','argument','formatting')),
                    description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved')),
                    source_ref TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, resolved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS glossary_terms (
                    id INTEGER PRIMARY KEY, canonical_term TEXT NOT NULL UNIQUE, symbol TEXT NOT NULL DEFAULT '',
                    aliases_forbidden_json TEXT NOT NULL DEFAULT '[]', definition TEXT NOT NULL DEFAULT '',
                    first_section TEXT NOT NULL DEFAULT '', locked INTEGER NOT NULL DEFAULT 0 CHECK(locked IN (0,1)),
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS claims_ledger (
                    id INTEGER PRIMARY KEY, claim_text TEXT NOT NULL, epistemic_type TEXT NOT NULL CHECK(epistemic_type IN
                        ('user_requirement','paper_evidence','working_hypothesis','missing_gap')),
                    qualifiers TEXT NOT NULL DEFAULT '', source_section TEXT NOT NULL DEFAULT '',
                    verified_in_section TEXT NOT NULL DEFAULT '', doc_path TEXT NOT NULL DEFAULT '',
                    doc_hash TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'active' CHECK(status IN
                        ('active','needs_verify','retracted')), created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS locked_facts (
                    id INTEGER PRIMARY KEY, fact_key TEXT NOT NULL UNIQUE, value_text TEXT NOT NULL,
                    numeric_value REAL, unit_or_scope TEXT NOT NULL DEFAULT '', source_section TEXT NOT NULL DEFAULT '',
                    doc_path TEXT NOT NULL DEFAULT '', doc_hash TEXT NOT NULL DEFAULT '',
                    needs_verify INTEGER NOT NULL DEFAULT 0 CHECK(needs_verify IN (0,1)), updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS revision_decisions (
                    id INTEGER PRIMARY KEY, summary TEXT NOT NULL, rationale TEXT NOT NULL DEFAULT '',
                    affected_sections_json TEXT NOT NULL DEFAULT '[]', forbidden_regression TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','superseded')),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS consistency_alerts (
                    id INTEGER PRIMARY KEY, severity TEXT NOT NULL CHECK(severity IN ('high','medium','low')),
                    category TEXT NOT NULL CHECK(category IN
                        ('glossary','metric_conflict','regression','charter_drift','stale_ref','unfulfilled_claim')),
                    message TEXT NOT NULL, section_key TEXT NOT NULL DEFAULT '', doc_path TEXT NOT NULL DEFAULT '',
                    evidence_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','acknowledged','resolved')),
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT '', resolved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS memory_cursors (
                    cursor_key TEXT PRIMARY KEY, last_value TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS ledger_fts
                    USING fts5(kind UNINDEXED, item_id UNINDEXED, tokens, tokenize='unicode61');
            """)

            columns = {row["name"] for row in self.db.execute("PRAGMA table_info(consistency_alerts)")}
            if "updated_at" not in columns:
                self.db.execute("ALTER TABLE consistency_alerts ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
            for sql in (
                "CREATE INDEX IF NOT EXISTS outline_sections_doc_path ON outline_sections(doc_path)",
                "CREATE INDEX IF NOT EXISTS claims_ledger_doc_path ON claims_ledger(doc_path)",
                "CREATE INDEX IF NOT EXISTS locked_facts_doc_path ON locked_facts(doc_path)",
                "CREATE INDEX IF NOT EXISTS consistency_alerts_status_category ON consistency_alerts(status,category)",
            ):
                self.db.execute(sql)
            self.db.execute(
                "INSERT OR IGNORE INTO writing_charter(id,updated_at) VALUES (1,?)", (utc_now(),)
            )
            self.db.commit()
        except Exception:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @staticmethod
    def _json(value, *, default=None):
        if value is None:
            value = [] if default is None else default
        if not isinstance(value, (list, dict)):
            raise ValueError(tr("结构化字段必须为列表或对象。"))
        return json_text(value)

    def _index(self, kind, item_id, text):
        self.db.execute("DELETE FROM ledger_fts WHERE kind=? AND item_id=?", (kind, str(item_id)))
        if text.strip():
            self.db.execute(
                "INSERT INTO ledger_fts(kind,item_id,tokens) VALUES (?,?,?)",
                (kind, str(item_id), tokenize_for_fts(text)),
            )

    def get_charter(self) -> dict:
        row = self.db.execute("SELECT * FROM writing_charter WHERE id=1").fetchone()
        result = decode_row(row)
        result["locked"] = bool(result["locked"])
        return result

    def update_charter(self, *, actor="agent", reason="", locked=None, **changes) -> dict:
        if actor not in {"agent", "user"}:
            raise ValueError(tr("actor 必须为 agent 或 user。"))
        allowed = {"core_thesis", "doc_type", "scope_in", "scope_out", "audience_tone", "locked_rules"}
        if changes.keys() - allowed:
            raise ValueError(tr("不支持的方向锚字段。"))
        with transaction(self.db):
            old = self.get_charter()
            if old["locked"] and actor == "agent":
                raise CharterLockedError(tr("方向锚已由用户锁定，agent 不得修改或解锁；请由用户显式调整。"))
            data = {key: old[key] for key in allowed}
            data.update(changes)
            for key in ("core_thesis", "doc_type", "audience_tone"):
                data[key] = str(data[key] or "").strip()
            for key in ("scope_in", "scope_out", "locked_rules"):
                data[key] = string_list(data[key])
            new_locked = old["locked"] if locked is None else int(bool(locked))
            now = utc_now()
            version = old["version"] + 1
            snapshot = {
                "id": 1, **data, "locked": bool(new_locked), "version": version, "updated_at": now,
            }
            self.db.execute(
                "INSERT INTO charter_history(charter_json,actor,reason,created_at) VALUES (?,?,?,?)",
                (json_text(snapshot), actor, str(reason or ""), now),
            )
            self.db.execute(
                "UPDATE writing_charter SET core_thesis=?,doc_type=?,scope_in_json=?,scope_out_json=?,"
                "audience_tone=?,locked_rules_json=?,locked=?,version=?,updated_at=? WHERE id=1",
                (data["core_thesis"], data["doc_type"], json_text(data["scope_in"]), json_text(data["scope_out"]),
                 data["audience_tone"], json_text(data["locked_rules"]), new_locked, version, now),
            )
            return self.get_charter()

    def charter_history(self) -> list[dict]:
        return [decode_row(row) for row in self.db.execute("SELECT * FROM charter_history ORDER BY id")]

    def upsert_section(self, section_key: str, *, order_index=0, title="", required_points=None,
                       planned_evidence=None, status="planned", doc_path="", doc_anchor="",
                       doc_hash="", written_summary="") -> dict:
        section_key = str(section_key or "").strip()
        if not section_key or status not in {"planned", "drafting", "drafted", "needs_revision", "done"}:
            raise ValueError(tr("章节 key 或状态无效。"))
        now = utc_now()
        with transaction(self.db):
            self.db.execute(
                "INSERT INTO outline_sections(section_key,order_index,title,required_points_json,planned_evidence_json,"
                "status,doc_path,doc_anchor,doc_hash,written_summary,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(section_key) DO UPDATE SET order_index=excluded.order_index,title=excluded.title,"
                "required_points_json=excluded.required_points_json,planned_evidence_json=excluded.planned_evidence_json,"
                "status=excluded.status,doc_path=excluded.doc_path,doc_anchor=excluded.doc_anchor,"
                "doc_hash=excluded.doc_hash,written_summary=excluded.written_summary,updated_at=excluded.updated_at",
                (section_key, int(order_index), title.strip(), self._json(required_points),
                 self._json(planned_evidence), status, doc_path.strip(), doc_anchor.strip(), doc_hash.strip(),
                 written_summary.strip(), now),
            )
            row = self.db.execute("SELECT * FROM outline_sections WHERE section_key=?", (section_key,)).fetchone()
            result = decode_row(row)
            self._index("section", section_key, " ".join(
                [result["title"], result["written_summary"], *result["required_points"], *result["planned_evidence"]]
            ))
            return result

    def list_sections(self) -> list[dict]:
        return [decode_row(row) for row in self.db.execute(
            "SELECT * FROM outline_sections ORDER BY order_index,section_key"
        )]

    def mark_section_drafted(self, section_key: str, *, doc_path: str, doc_hash: str,
                             written_summary: str, doc_anchor: str = "") -> dict:
        if not doc_path.strip() or not doc_hash.strip():
            raise ValueError(tr("已起草章节必须登记文档路径和哈希。"))
        with transaction(self.db):
            row = self.db.execute("SELECT * FROM outline_sections WHERE section_key=?", (section_key,)).fetchone()
            if row is None:
                raise ValueError(tr("章节不存在。"))
            self.db.execute(
                "UPDATE outline_sections SET status='drafted',doc_path=?,doc_hash=?,doc_anchor=?,"
                "written_summary=?,needs_verify=0,updated_at=? WHERE section_key=?",
                (doc_path.strip(), doc_hash.strip(), doc_anchor.strip(), written_summary.strip(), utc_now(), section_key),
            )
            result = decode_row(self.db.execute(
                "SELECT * FROM outline_sections WHERE section_key=?", (section_key,)
            ).fetchone())
            self._index("section", section_key, " ".join(
                [result["title"], result["written_summary"], *result["required_points"], *result["planned_evidence"]]
            ))
            return result

    def add_open_gap(self, section_key: str, gap_type: str, description: str, *, source_ref="") -> dict:
        section_key = str(section_key or "").strip()
        if gap_type not in {"data", "citation", "method", "argument", "formatting"} or not description.strip():
            raise ValueError(tr("待补项类型或描述无效。"))
        with transaction(self.db):
            if section_key and not self.db.execute(
                "SELECT 1 FROM outline_sections WHERE section_key=?", (section_key,)
            ).fetchone():
                raise ValueError(tr("章节不存在。"))
            cursor = self.db.execute(
                "INSERT INTO open_gaps(section_key,gap_type,description,source_ref,created_at) VALUES (?,?,?,?,?)",
                (section_key, gap_type, description.strip(), source_ref.strip(), utc_now()),
            )
            result = dict(self.db.execute("SELECT * FROM open_gaps WHERE id=?", (cursor.lastrowid,)).fetchone())
            self._index("gap", result["id"], " ".join(
                [result["section_key"], result["gap_type"], result["description"], result["source_ref"]]
            ))
            return result

    def resolve_open_gap(self, gap_id: int) -> dict:
        with transaction(self.db):
            self.db.execute("UPDATE open_gaps SET status='resolved',resolved_at=? WHERE id=?",
                            (utc_now(), gap_id))
            row = self.db.execute("SELECT * FROM open_gaps WHERE id=?", (gap_id,)).fetchone()
            if row is None:
                raise ValueError(tr("待补项不存在。"))
            return dict(row)

    def list_open_gaps(self, *, section_key: str = "", include_resolved=False) -> list[dict]:
        clauses, params = [], []
        if section_key:
            clauses.append("section_key=?")
            params.append(section_key)
        if not include_resolved:
            clauses.append("status='open'")
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM open_gaps" + where + " ORDER BY id", params
        )]

    def upsert_term(self, canonical_term: str, *, symbol="", aliases_forbidden=None, definition="",
                    first_section="", locked=False, actor="agent") -> dict:
        if actor not in {"agent", "user"}:
            raise ValueError(tr("actor 必须为 agent 或 user。"))
        if not canonical_term.strip():
            raise ValueError(tr("规范术语不能为空。"))
        aliases = string_list(aliases_forbidden) if aliases_forbidden is not None else []
        symbol, definition, first_section = symbol.strip(), definition.strip(), first_section.strip()
        with transaction(self.db):
            old = self.db.execute(
                "SELECT * FROM glossary_terms WHERE canonical_term=?", (canonical_term.strip(),)
            ).fetchone()
            if old and old["locked"] and actor == "agent" and (
                symbol != old["symbol"] or definition != old["definition"]
                or aliases != json.loads(old["aliases_forbidden_json"])
                or int(locked) != old["locked"] or first_section != old["first_section"]
            ):
                raise CharterLockedError(tr("锁定术语不能被静默修改，请由用户显式修订。"))
            now = utc_now()
            self.db.execute(
                "INSERT INTO glossary_terms(canonical_term,symbol,aliases_forbidden_json,definition,first_section,locked,updated_at)"
                " VALUES (?,?,?,?,?,?,?) ON CONFLICT(canonical_term) DO UPDATE SET symbol=excluded.symbol,"
                "aliases_forbidden_json=excluded.aliases_forbidden_json,definition=excluded.definition,"
                "first_section=excluded.first_section,locked=excluded.locked,updated_at=excluded.updated_at",
                (canonical_term.strip(), symbol, json_text(aliases), definition, first_section, int(locked), now),
            )
            row = decode_row(self.db.execute(
                "SELECT * FROM glossary_terms WHERE canonical_term=?", (canonical_term.strip(),)
            ).fetchone())
            self._index("term", row["id"], " ".join(
                [row["canonical_term"], row["symbol"], row["definition"], *row["aliases_forbidden"]]
            ))
            return row

    def add_claim(self, claim_text: str, *, epistemic_type="working_hypothesis", qualifiers="",
                  source_section="", verified_in_section="", doc_path="", doc_hash="", status="active") -> dict:
        if epistemic_type not in {"user_requirement", "paper_evidence", "working_hypothesis", "missing_gap"}:
            raise ValueError(tr("主张类型无效。"))
        if status not in {"active", "needs_verify", "retracted"} or not claim_text.strip():
            raise ValueError(tr("主张内容或状态无效。"))
        now = utc_now()
        with transaction(self.db):
            cursor = self.db.execute(
                "INSERT INTO claims_ledger(claim_text,epistemic_type,qualifiers,source_section,verified_in_section,"
                "doc_path,doc_hash,status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (claim_text.strip(), epistemic_type, qualifiers.strip(), source_section.strip(),
                 verified_in_section.strip(), doc_path.strip(), doc_hash.strip(), status, now, now),
            )
            row = decode_row(self.db.execute("SELECT * FROM claims_ledger WHERE id=?", (cursor.lastrowid,)).fetchone())
            self._index("claim", row["id"], " ".join(
                [row["claim_text"], row["qualifiers"], row["source_section"]]
            ))
            return row

    def upsert_locked_fact(self, fact_key: str, value_text: str, *, numeric_value=None,
                           unit_or_scope="", source_section="", doc_path="", doc_hash="",
                           needs_verify=False) -> dict:
        if not fact_key.strip() or not value_text.strip():
            raise ValueError(tr("锁定事实需要 key 和 value。"))
        if numeric_value is not None and not math.isfinite(float(numeric_value)):
            raise ValueError(tr("numeric_value 必须为有限数字。"))
        now = utc_now()
        with transaction(self.db):
            self.db.execute(
                "INSERT INTO locked_facts(fact_key,value_text,numeric_value,unit_or_scope,source_section,doc_path,"
                "doc_hash,needs_verify,updated_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(fact_key) DO UPDATE SET "
                "value_text=excluded.value_text,numeric_value=excluded.numeric_value,unit_or_scope=excluded.unit_or_scope,"
                "source_section=excluded.source_section,doc_path=excluded.doc_path,doc_hash=excluded.doc_hash,"
                "needs_verify=excluded.needs_verify,updated_at=excluded.updated_at",
                (fact_key.strip(), value_text.strip(), numeric_value, unit_or_scope.strip(), source_section.strip(),
                 doc_path.strip(), doc_hash.strip(), int(needs_verify), now),
            )
            row = decode_row(self.db.execute(
                "SELECT * FROM locked_facts WHERE fact_key=?", (fact_key.strip(),)
            ).fetchone())
            self._index("fact", row["id"], " ".join(
                [row["fact_key"], row["value_text"], row["unit_or_scope"], row["source_section"]]
            ))
            return row

    def record_revision_decision(self, summary: str, *, rationale="", affected_sections=None,
                                 forbidden_regression="", status="active") -> dict:
        if status not in {"active", "superseded"} or not summary.strip():
            raise ValueError(tr("修改决策无效。"))
        with transaction(self.db):
            cursor = self.db.execute(
                "INSERT INTO revision_decisions(summary,rationale,affected_sections_json,forbidden_regression,status,created_at)"
                " VALUES (?,?,?,?,?,?)",
                (summary.strip(), rationale.strip(), self._json(affected_sections),
                 forbidden_regression.strip(), status, utc_now()),
            )
            row = decode_row(self.db.execute(
                "SELECT * FROM revision_decisions WHERE id=?", (cursor.lastrowid,)
            ).fetchone())
            self._index("decision", row["id"], " ".join(
                [row["summary"], row["rationale"], row["forbidden_regression"], *row["affected_sections"]]
            ))
            return row

    def sync_document_hash(self, doc_path: str, new_hash: str) -> dict:
        doc_path = str(doc_path or "").strip()
        new_hash = str(new_hash or "").strip()
        affected = {"sections": [], "claims": [], "locked_facts": [], "alerts": []}
        if not doc_path.strip() or not new_hash.strip():
            raise ValueError(tr("文档路径和新哈希不能为空。"))
        with transaction(self.db):
            now = utc_now()
            for row in self.db.execute(
                "SELECT * FROM outline_sections WHERE doc_path=? AND doc_hash<>? AND doc_hash<>''",
                (doc_path, new_hash),
            ).fetchall():
                self.db.execute("UPDATE outline_sections SET needs_verify=1,status='needs_revision',updated_at=? WHERE section_key=?",
                                (now, row["section_key"]))
                affected["sections"].append(row["section_key"])
                affected["alerts"].append(self._alert(
                    "high", "stale_ref", f"章节 {row['section_key']} 引用文档已变化：{doc_path}",
                    section_key=row["section_key"], doc_path=doc_path,
                    evidence={"old_hash": row["doc_hash"], "new_hash": new_hash},
                )[0])
            for row in self.db.execute(
                "SELECT * FROM claims_ledger WHERE doc_path=? AND doc_hash<>? AND doc_hash<>''",
                (doc_path, new_hash),
            ).fetchall():
                self.db.execute("UPDATE claims_ledger SET status='needs_verify',updated_at=? WHERE id=?",
                                (now, row["id"]))
                affected["claims"].append(row["id"])
                affected["alerts"].append(self._alert(
                    "high", "stale_ref", f"主张 {row['id']} 引用文档已变化：{doc_path}",
                    doc_path=doc_path, evidence={"old_hash": row["doc_hash"], "new_hash": new_hash},
                )[0])
            for row in self.db.execute(
                "SELECT * FROM locked_facts WHERE doc_path=? AND doc_hash<>? AND doc_hash<>''",
                (doc_path, new_hash),
            ).fetchall():
                self.db.execute("UPDATE locked_facts SET needs_verify=1,updated_at=? WHERE id=?", (now, row["id"]))
                affected["locked_facts"].append(row["id"])
                affected["alerts"].append(self._alert(
                    "high", "stale_ref", f"锁定数值 {row['fact_key']} 引用文档已变化：{doc_path}",
                    doc_path=doc_path, evidence={"old_hash": row["doc_hash"], "new_hash": new_hash},
                )[0])
        return affected

    def _alert(self, severity, category, message, *, section_key="", doc_path="", evidence=None):
        evidence = evidence or {}
        existing = self.db.execute(
            "SELECT id,status,severity,evidence_json FROM consistency_alerts WHERE category=? AND message=? AND section_key=? AND doc_path=? "
            "ORDER BY id DESC LIMIT 1", (category, message, section_key, doc_path),
        ).fetchone()
        if existing and existing["status"] in {"open", "acknowledged"}:
            evidence_json = json_text(evidence)
            if existing["severity"] != severity or existing["evidence_json"] != evidence_json:
                self.db.execute(
                    "UPDATE consistency_alerts SET severity=?,evidence_json=?,updated_at=? WHERE id=?",
                    (severity, evidence_json, utc_now(), existing["id"]),
                )
            return existing["id"], False
        now = utc_now()
        cursor = self.db.execute(
            "INSERT INTO consistency_alerts(severity,category,message,section_key,doc_path,evidence_json,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (severity, category, message, section_key, doc_path, json_text(evidence), now, now),
        )
        return cursor.lastrowid, True

    @staticmethod
    def _literal_pattern(text):
        pattern = re.escape(text)
        if re.match(r"[A-Za-z0-9_]", text[0]):
            pattern = r"(?<![A-Za-z0-9_])" + pattern
        if re.match(r"[A-Za-z0-9_]", text[-1]):
            pattern += r"(?![A-Za-z0-9_])"
        return pattern

    @staticmethod
    def _number(text):
        values = []
        for match in re.finditer(
            r"(?<![A-Za-z0-9_.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?(?:[ \t]*%)?", text
        ):
            raw = re.sub(r"\s+", "", match.group().replace(",", ""))
            try:
                value = float(raw.rstrip("%"))
            except ValueError:
                continue
            values.append((match.start(), match.end(), value, raw.endswith("%")))
        return values

    def audit_text(self, text: str, *, doc_path="", section_key="") -> list[dict]:
        if not isinstance(text, str):
            raise ValueError(tr("巡检文本必须是字符串。"))
        findings = []
        with transaction(self.db):
            for term in self.db.execute("SELECT * FROM glossary_terms").fetchall():
                for alias in json.loads(term["aliases_forbidden_json"]):
                    if alias and re.search(self._literal_pattern(alias), text, re.IGNORECASE):
                        findings.append(("medium", "glossary",
                                         f"使用了禁用术语变体“{alias}”，应改为“{term['canonical_term']}”。",
                                         {"alias": alias, "canonical": term["canonical_term"]}))
            for fact in self.db.execute("SELECT * FROM locked_facts WHERE needs_verify=0").fetchall():
                if fact["numeric_value"] is None:
                    continue
                for mention in re.finditer(self._literal_pattern(fact["fact_key"]), text, re.IGNORECASE):
                    tail = re.split(r"[。；;！!？?\n]|\.(?!\d)", text[mention.end():], maxsplit=1)[0]
                    # shortcut: 仅识别同分句内 24 字符内的直接数值，复杂指代需语义巡检。
                    for start, end, value, _percent in self._number(tail):
                        if start >= 24:
                            break
                        prefix = tail[:start]
                        if re.search(r"(?:第|图|表|(?<![A-Za-z0-9_])(?:Section|Table|Figure))\s*$",
                                     prefix, re.IGNORECASE):
                            continue
                        if prefix.strip() and not re.search(r"[=:：为是约达(（]\s*$", prefix):
                            continue
                        if abs(value - fact["numeric_value"]) > 1e-9:
                            found = tail[start:end]
                            findings.append(("high", "metric_conflict",
                                             f"锁定事实“{fact['fact_key']}”附近出现数值 {found}，"
                                             f"与锁定值“{fact['value_text']}”冲突。",
                                             {"fact_key": fact["fact_key"], "found": found,
                                              "expected": fact["value_text"], "position": mention.end() + start}))
                        break
            for decision in self.db.execute(
                "SELECT * FROM revision_decisions WHERE status='active' AND forbidden_regression<>''"
            ).fetchall():
                if decision["forbidden_regression"].casefold() in text.casefold():
                    findings.append(("high", "regression",
                                     f"重新引入已禁止的回退内容：“{decision['forbidden_regression']}”。",
                                     {"decision_id": decision["id"]}))
            charter = self.get_charter()
            for excluded in charter["scope_out"]:
                if excluded and excluded.casefold() in text.casefold():
                    findings.append(("high", "charter_drift",
                                     f"文本引入方向锚排除的主题：“{excluded}”。", {"excluded": excluded}))
            matched_alerts = {}
            for severity, category, message, evidence in findings:
                alert_id, is_new = self._alert(severity, category, message, section_key=section_key,
                                               doc_path=doc_path, evidence=evidence)
                row = self.db.execute("SELECT * FROM consistency_alerts WHERE id=?", (alert_id,)).fetchone()
                if is_new or row["status"] == "open":
                    matched_alerts[alert_id] = decode_row(row)
        return list(matched_alerts.values())

    def list_alerts(self, *, status=None) -> list[dict]:
        query, params = "SELECT * FROM consistency_alerts", []
        if status:
            query += " WHERE status=?"
            params.append(status)
        return [decode_row(row) for row in self.db.execute(query + " ORDER BY id", params)]

    def get_cursor(self, cursor_key: str) -> str | None:
        row = self.db.execute(
            "SELECT last_value FROM memory_cursors WHERE cursor_key=?", (cursor_key,)
        ).fetchone()
        return row["last_value"] if row else None

    def set_cursor(self, cursor_key: str, last_value) -> None:
        with transaction(self.db):
            self.db.execute(
                "INSERT INTO memory_cursors(cursor_key,last_value,updated_at) VALUES (?,?,?) "
                "ON CONFLICT(cursor_key) DO UPDATE SET last_value=excluded.last_value,"
                "updated_at=excluded.updated_at",
                (cursor_key, str(last_value), utc_now()),
            )

    def render_control_brief(self, query="", *, active_section="", max_tokens=2000) -> str:
        charter = self.get_charter()
        anchor = "\n".join([
            f"核心论题：{charter['core_thesis']}", f"文稿类型：{charter['doc_type']}",
            f"纳入范围：{'、'.join(charter['scope_in'])}", f"排除范围：{'、'.join(charter['scope_out'])}",
            f"读者/语气：{charter['audience_tone']}",
            f"锁定规则：{'、'.join(charter['locked_rules'])}",
        ])
        if estimate_tokens("【方向锚】\n" + anchor) > max_tokens:
            raise ValueError(tr("方向锚超过控制简报预算，拒绝截断硬锁内容。"))
        sections = self.list_sections()
        current = next((item for item in sections if item["section_key"] == active_section), None)
        next_section = next((item for item in sections if item["status"] in {"planned", "drafting", "needs_revision"}), None)
        progress = "\n".join(
            f"{item['section_key']} {item['title']} [{item['status']}]"
            for item in sections
        )
        current_text = ""
        if current:
            current_text = "当前必写点：" + "、".join(current["required_points"]) + "\n" + current["written_summary"]
        if next_section and next_section is not current:
            current_text += ("\n下一节：" + next_section["section_key"] + " "
                             + next_section["title"] + "；必写点：" + "、".join(next_section["required_points"]))
        previous = None
        if current:
            previous = next((item for item in sections if item["order_index"] == current["order_index"] - 1), None)
        if previous and previous["written_summary"]:
            current_text += "\n上一节摘要：" + previous["written_summary"]
        gaps = "\n".join(f"{g['section_key']} [{g['gap_type']}] {g['description']}"
                         for g in self.list_open_gaps())
        alerts = "\n".join(f"[{a['severity']}] {a['message']}"
                           for a in self.list_alerts(status="open") if a["severity"] == "high")
        query_part = ""
        if query and (match := build_fts_query(query)):
            rows = self.db.execute(
                "SELECT kind,item_id FROM ledger_fts WHERE ledger_fts MATCH ? ORDER BY bm25(ledger_fts) LIMIT 12",
                (match,),
            ).fetchall()
            registers = {
                "section": ("outline_sections", "section_key", ("title", "written_summary")),
                "gap": ("open_gaps", "id", ("description", "source_ref")),
                "term": ("glossary_terms", "id", ("canonical_term", "symbol", "definition")),
                "claim": ("claims_ledger", "id", ("claim_text", "qualifiers")),
                "fact": ("locked_facts", "id", ("fact_key", "value_text", "unit_or_scope")),
                "decision": ("revision_decisions", "id", ("summary", "rationale")),
            }
            grouped = {}
            for row in rows:
                grouped.setdefault(row["kind"], []).append(row["item_id"])
            fetched = {}
            for kind, item_ids in grouped.items():
                table, key, fields = registers[kind]
                placeholders = ",".join("?" for _ in item_ids)
                fetched[kind] = {
                    str(item[key]): item for item in self.db.execute(
                        f"SELECT * FROM {table} WHERE {key} IN ({placeholders})", item_ids
                    )
                }
            summaries = []
            for row in rows:
                table, key, fields = registers[row["kind"]]
                item = fetched[row["kind"]].get(str(row["item_id"]))
                if item:
                    summaries.append("；".join(item[field] for field in fields if item[field]))
            query_part = "\n".join(summaries)
        terms = "\n".join(f"{t['canonical_term']}：{t['definition']}" for t in
                          [decode_row(row) for row in self.db.execute("SELECT * FROM glossary_terms ORDER BY id")])
        facts = "\n".join(f"{f['fact_key']}={f['value_text']}" for f in
                          [dict(row) for row in self.db.execute("SELECT * FROM locked_facts WHERE needs_verify=0 ORDER BY id")])
        claims = "\n".join(c["claim_text"] for c in
                           [dict(row) for row in self.db.execute("SELECT * FROM claims_ledger WHERE status='active' ORDER BY id")])
        decisions = "\n".join(d["summary"] for d in
                              [decode_row(row) for row in self.db.execute("SELECT * FROM revision_decisions WHERE status='active' ORDER BY id DESC LIMIT 8")])
        body = pack_within_budget([
            ("方向锚", anchor, 0),
            ("待补项", gaps, 1),
            ("高风险告警", alerts, 1),
            ("章节进度", progress + ("\n" + current_text if current_text else ""), 2),
            ("术语", terms, 3), ("锁定数值", facts, 3), ("核心主张", claims, 3),
            ("相关登记", query_part, 3), ("近期修改决策", decisions, 4),
        ], max_tokens)
        return body

    def export_state(self) -> dict:
        tables = {
            "sections": "outline_sections", "open_gaps": "open_gaps", "glossary": "glossary_terms",
            "claims": "claims_ledger", "locked_facts": "locked_facts",
            "decisions": "revision_decisions", "alerts": "consistency_alerts",
        }
        data = {"charter": self.get_charter(), "sections": self.list_sections(),
                "charter_history": self.charter_history(),
                "cursors": [dict(row) for row in self.db.execute("SELECT * FROM memory_cursors ORDER BY cursor_key")]}
        for key, table in tables.items():
            if key != "sections":
                data[key] = [decode_row(row) for row in self.db.execute(f"SELECT * FROM {table} ORDER BY id")]
        data["stats"] = {
            key: self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for key, table in tables.items()
        }
        return data


# i18n: not-user-visible — prompt/tool-layer text.
def open_writing_ledger(data_root: Path, project_id: str) -> WritingMemoryLedger:
    if not str(project_id).strip() or Path(project_id).name != project_id or project_id in {".", ".."}:
        raise ValueError(tr("project_id 必须是单个项目目录名。"))
    return WritingMemoryLedger(Path(data_root) / "writing" / project_id)
