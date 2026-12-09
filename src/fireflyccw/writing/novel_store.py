"""Project-isolated story bible, characters, plot threads and chapter cards."""

from __future__ import annotations

import json
from pathlib import Path

from fireflyccw.memory.core import (
    build_fts_query, connect_sqlite, decode_row, json_text, tokenize_for_fts, transaction, utc_now,
)
from fireflyccw.runtime import identifier
from ..i18n import tr


THREAD_TYPES = {"foreshadowing", "arc", "timeline"}
THREAD_STATUSES = {"open", "progressed", "resolved"}
CHAPTER_STATUSES = {"planned", "drafted", "polished"}
_KEYS = {"story_bible": "id", "characters": "char_key",
         "plot_threads": "id", "chapter_cards": "chapter_key"}
_KINDS = {**{key: key for key in _KEYS}, "character": "characters",
           "plot_thread": "plot_threads", "chapter_card": "chapter_cards"}
MAX_KEY_LENGTH = 200
MAX_TEXT_LENGTH = 20_000
MAX_LIST_ITEMS = 200
MAX_JSON_BYTES = 100_000


def _filled(value):
    return value is not None and (bool(value.strip()) if isinstance(value, str) else value != [] and value != {})


# i18n: not-user-visible — prompt/tool-layer text.
def _key(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(tr("{label} 不能为空，且必须为字符串。", label=label))
    value = value.strip()
    if len(value) > MAX_KEY_LENGTH:
        raise ValueError(tr("{label} 长度不能超过 {MAX_KEY_LENGTH}。", label=label, MAX_KEY_LENGTH=MAX_KEY_LENGTH))
    return value


# i18n: not-user-visible — prompt/tool-layer text.
def _validate_value(value, label):
    if isinstance(value, str):
        if len(value) > MAX_TEXT_LENGTH:
            raise ValueError(tr("{label} 长度不能超过 {MAX_TEXT_LENGTH}。", label=label, MAX_TEXT_LENGTH=MAX_TEXT_LENGTH))
    elif isinstance(value, (list, tuple)):
        if len(value) > MAX_LIST_ITEMS:
            raise ValueError(tr("{label} 项数不能超过 {MAX_LIST_ITEMS}。", label=label, MAX_LIST_ITEMS=MAX_LIST_ITEMS))
        for item in value:
            _validate_value(item, label)
    elif isinstance(value, dict):
        if len(value) > MAX_LIST_ITEMS:
            raise ValueError(tr("{label} 项数不能超过 {MAX_LIST_ITEMS}。", label=label, MAX_LIST_ITEMS=MAX_LIST_ITEMS))
        for key, item in value.items():
            _validate_value(str(key), label)
            _validate_value(item, label)
    try:
        if isinstance(value, (list, tuple, dict)) and len(json_text(value).encode("utf-8")) > MAX_JSON_BYTES:
            raise ValueError(tr("{label} JSON 数据不能超过 {MAX_JSON_BYTES} 字节。", label=label, MAX_JSON_BYTES=MAX_JSON_BYTES))
    except TypeError:
        pass


# i18n: not-user-visible — prompt/tool-layer text.
def _choice(value, allowed, label):
    if value and value not in allowed:
        raise ValueError(tr("{label} 必须为 {value2}。", label=label, value2=tr("、").join(sorted(allowed))))


# i18n: not-user-visible — prompt/tool-layer text.
def _thread_id(value):
    if type(value) is not int or value < 1:
        raise ValueError(tr("thread_id 必须为正整数。"))
    return value


# i18n: not-user-visible — prompt/tool-layer text.
class ProjectNovelStore:
    def __init__(self, project_dir: Path):
        self.project_dir = Path(project_dir)
        self.path = self.project_dir / "novel_bible.sqlite"
        self.db = connect_sqlite(self.path)
        try:
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS story_bible (
                    id INTEGER PRIMARY KEY CHECK (id=1),
                    title TEXT NOT NULL DEFAULT '', genre TEXT NOT NULL DEFAULT '',
                    pov TEXT NOT NULL DEFAULT '', tone_style TEXT NOT NULL DEFAULT '',
                    premise TEXT NOT NULL DEFAULT '', world_rules TEXT NOT NULL DEFAULT '',
                    style_taboos TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS characters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, char_key TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL, role TEXT NOT NULL DEFAULT '',
                    personality TEXT NOT NULL DEFAULT '', speech_style TEXT NOT NULL DEFAULT '',
                    motivation TEXT NOT NULL DEFAULT '', current_state TEXT NOT NULL DEFAULT '',
                    knowledge_boundary TEXT NOT NULL DEFAULT '',
                    relationships_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS plot_threads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    thread_type TEXT NOT NULL DEFAULT 'foreshadowing'
                        CHECK (thread_type IN ('foreshadowing','arc','timeline')),
                    title TEXT NOT NULL, setup_chapter TEXT NOT NULL DEFAULT '',
                    payoff_chapter TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','progressed','resolved')),
                    detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chapter_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, chapter_key TEXT NOT NULL UNIQUE,
                    order_index INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL,
                    pov_character TEXT NOT NULL DEFAULT '', goal_conflict TEXT NOT NULL DEFAULT '',
                    beats_json TEXT NOT NULL DEFAULT '[]', hook TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned','drafted','polished')),
                    summary TEXT NOT NULL DEFAULT '', doc_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS novel_fts
                    USING fts5(kind UNINDEXED, item_key UNINDEXED, body, tokenize='unicode61');
            """)
            self.db.commit()
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None

    def _get(self, table, key):
        row = self.db.execute(f"SELECT * FROM {table} WHERE {_KEYS[table]}=?", (key,)).fetchone()
        return decode_row(row) if row is not None else None

    def _index(self, table, item):
        key = str(item[_KEYS[table]])
        self.db.execute("DELETE FROM novel_fts WHERE kind=? AND item_key=?", (table, key))
        self.db.execute("INSERT INTO novel_fts (kind,item_key,body) VALUES (?,?,?)",
                        (table, key, tokenize_for_fts(json_text(item))))

    def _upsert(self, table, key, values, *, required=""):
        # Only the fixed wrappers below supply SQL identifiers; all user values are bound.
        for field, value in values.items():
            if value is None:
                continue
            if field == "relationships":
                if not isinstance(value, (dict, list)):
                    raise ValueError(tr("relationships 必须为对象或列表。"))
            elif field == "beats":
                if not isinstance(value, list):
                    raise ValueError(tr("beats 必须为列表。"))
            elif field == "order_index":
                if type(value) is not int:
                    raise ValueError(tr("order_index 必须为整数。"))
            elif not isinstance(value, str):
                raise ValueError(tr("{field} 必须为字符串。", field=field))
            _validate_value(value, field)
        if key is not None:
            _validate_value(str(key), "key")
        with transaction(self.db):
            old = self._get(table, key) if key is not None else None
            if table == "plot_threads" and key is not None and old is None:
                raise ValueError(tr("指定的伏笔/情节线不存在。"))
            if old is None and required and not _filled(values[required]):
                raise ValueError(tr("新条目的 {required} 不能为空。", required=required))
            supplied = {}
            for field, value in values.items():
                if not _filled(value):
                    continue
                if field == "relationships" and isinstance(value, dict) and old:
                    previous = old["relationships"]
                    if isinstance(previous, dict):
                        value = {**previous, **{k: v for k, v in value.items() if _filled(v)}}
                column = field + "_json" if field in {"relationships", "beats"} else field
                supplied[column] = json_text(value) if column.endswith("_json") else value
            now = utc_now()
            supplied["updated_at"] = now
            if old:
                assignments = ",".join(f"{column}=?" for column in supplied)
                self.db.execute(f"UPDATE {table} SET {assignments} WHERE {_KEYS[table]}=?",
                                [*supplied.values(), key])
            else:
                if key is not None:
                    supplied[_KEYS[table]] = key
                if table != "story_bible":
                    supplied["created_at"] = now
                columns = ",".join(supplied)
                marks = ",".join("?" for _ in supplied)
                cursor = self.db.execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})",
                                         list(supplied.values()))
                if key is None:
                    key = cursor.lastrowid
            item = self._get(table, key)
            self._index(table, item)
        return item

    def get_story_bible(self) -> dict:
        return self._get("story_bible", 1) or {}

    def upsert_story_bible(self, *, title="", genre="", pov="", tone_style="", premise="",
                          world_rules="", style_taboos="") -> dict:
        return self._upsert("story_bible", 1, {
            "title": title, "genre": genre, "pov": pov, "tone_style": tone_style,
            "premise": premise, "world_rules": world_rules, "style_taboos": style_taboos,
        })

    def upsert_character(self, char_key, *, name="", role="", personality="", speech_style="",
                         motivation="", current_state="", knowledge_boundary="", relationships=None) -> dict:
        return self._upsert("characters", _key(char_key, "char_key"), {
            "name": name, "role": role, "personality": personality, "speech_style": speech_style,
            "motivation": motivation, "current_state": current_state,
            "knowledge_boundary": knowledge_boundary, "relationships": relationships,
        }, required="name")

    def list_characters(self) -> list[dict]:
        return [decode_row(row) for row in self.db.execute("SELECT * FROM characters ORDER BY id")]

    def _delete(self, table, key) -> bool:
        with transaction(self.db):
            deleted = self.db.execute(f"DELETE FROM {table} WHERE {_KEYS[table]}=?", (key,)).rowcount > 0
            self.db.execute("DELETE FROM novel_fts WHERE kind=? AND item_key=?", (table, str(key)))
        return deleted

    def delete_character(self, char_key) -> bool:
        return self._delete("characters", _key(char_key, "char_key"))

    def upsert_plot_thread(self, *, thread_id=None, thread_type="", title="", setup_chapter="",
                           payoff_chapter="", status="", detail="") -> dict:
        if thread_id is not None:
            _thread_id(thread_id)
        _choice(thread_type, THREAD_TYPES, "thread_type")
        _choice(status, THREAD_STATUSES, "status")
        return self._upsert("plot_threads", thread_id, {
            "thread_type": thread_type, "title": title, "setup_chapter": setup_chapter,
            "payoff_chapter": payoff_chapter, "status": status, "detail": detail,
        }, required="title")

    def list_plot_threads(self, *, thread_type="", status="") -> list[dict]:
        _choice(thread_type, THREAD_TYPES, "thread_type")
        _choice(status, THREAD_STATUSES, "status")
        clauses, params = [], []
        for column, value in (("thread_type", thread_type), ("status", status)):
            if value:
                clauses.append(f"{column}=?")
                params.append(value)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return [decode_row(row) for row in self.db.execute(
            "SELECT * FROM plot_threads" + where + " ORDER BY id", params)]

    def set_plot_thread_status(self, thread_id, status) -> dict | None:
        _thread_id(thread_id)
        _key(status, "status")
        _choice(status, THREAD_STATUSES, "status")
        with transaction(self.db):
            if not self.db.execute("UPDATE plot_threads SET status=?, updated_at=? WHERE id=?",
                                   (status, utc_now(), thread_id)).rowcount:
                return None
            item = self._get("plot_threads", thread_id)
            self._index("plot_threads", item)
        return item

    def delete_plot_thread(self, thread_id) -> bool:
        return self._delete("plot_threads", _thread_id(thread_id))

    def upsert_chapter_card(self, chapter_key, *, order_index=None, title="", pov_character="",
                           goal_conflict="", beats=None, hook="", status="", summary="", doc_path="") -> dict:
        _choice(status, CHAPTER_STATUSES, "status")
        return self._upsert("chapter_cards", _key(chapter_key, "chapter_key"), {
            "order_index": order_index, "title": title, "pov_character": pov_character,
            "goal_conflict": goal_conflict, "beats": beats, "hook": hook,
            "status": status, "summary": summary, "doc_path": doc_path,
        }, required="title")

    def list_chapter_cards(self) -> list[dict]:
        return [decode_row(row) for row in self.db.execute(
            "SELECT * FROM chapter_cards ORDER BY order_index, id")]

    def delete_chapter_card(self, chapter_key) -> bool:
        return self._delete("chapter_cards", _key(chapter_key, "chapter_key"))

    def search_bible(self, query: str, *, kind: str = "", limit: int = 10) -> dict:
        if not isinstance(query, str):
            raise ValueError(tr("query 必须为字符串。"))
        if kind and kind not in _KINDS:
            raise ValueError(tr("kind 必须为 story_bible、characters、plot_threads 或 chapter_cards。"))
        if type(limit) is not int:
            raise ValueError(tr("limit 必须为整数。"))
        limit = max(1, min(limit, 100))
        result = {"story_bible": {}, "characters": [], "plot_threads": [], "chapter_cards": []}
        clauses, params = [], []
        if query.strip():
            fts_query = build_fts_query(query)
            if not fts_query:
                return result
            clauses.append("novel_fts MATCH ?")
            params.append(fts_query)
        if kind:
            clauses.append("kind=?")
            params.append(_KINDS[kind])
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        order = "rank" if query.strip() else "rowid"
        for row in self.db.execute(
            f"SELECT kind,item_key FROM novel_fts{where} ORDER BY {order} LIMIT ?", [*params, limit],
        ):
            table = row["kind"]
            item = self._get(table, row["item_key"])
            if item is not None:
                if table == "story_bible":
                    result[table] = item
                else:
                    result[table].append(item)
        return result

    def export_state(self) -> dict:
        characters = self.list_characters()
        threads = self.list_plot_threads()
        chapters = self.list_chapter_cards()
        return {
            "story_bible": self.get_story_bible(), "characters": characters,
            "plot_threads": threads, "chapter_cards": chapters,
            "stats": {
                "characters": len(characters), "threads": len(threads), "chapters": len(chapters),
                "open_foreshadowing": sum(
                    item["thread_type"] == "foreshadowing" and item["status"] != "resolved"
                    for item in threads
                ),
            },
        }


def open_novel_store(data_root: Path, project_id: str) -> ProjectNovelStore:
    return ProjectNovelStore(Path(data_root) / "writing" / identifier(project_id))
