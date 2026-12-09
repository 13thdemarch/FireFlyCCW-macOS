"""Per-project persistent notes for the three-stage literature reading workflow."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fireflyccw.runtime import identifier
from fireflyccw.memory.core import build_fts_query, connect_sqlite, json_text, tokenize_for_fts, transaction, utc_now
from ..i18n import tr


SPECIES = {"method", "mechanism", "hybrid", "survey"}
STAGES = ("triaged", "deconstructed", "critiqued")
STAGE_ORDER = {stage: index for index, stage in enumerate(STAGES)}
PAPER_FIELDS = (
    "title", "authors", "year", "venue", "doi", "source_path", "species", "reading_stage",
    "position_in_field", "problem_solved", "author_insight", "method_mechanics",
    "experiment_setup", "achieved_level", "limitations_and_takeaways", "critique",
    "evidence_anchors", "linked_section_key",
)
MAP_FIELDS = (
    "overview", "subproblems", "glossary", "evolution", "experiment_norms",
    "frontier_summary", "reading_roadmap",
)
MAX_KEY_LENGTH = 200
MAX_TEXT_LENGTH = 20_000
MAX_LIST_ITEMS = 200
MAX_JSON_BYTES = 100_000


def _decode(row) -> dict | None:
    if row is None:
        return None
    result = dict(row)
    for key in list(result):
        if key.endswith("_json"):
            result[key[:-5]] = json.loads(result.pop(key))
    return result


def _filled(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, tuple, dict)):
        return bool(value)
    return True


def _json_value(value):
    value = value if value is not None else []
    _validate_value(value, "JSON")
    return json_text(value)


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
    if isinstance(value, (list, tuple, dict)) and len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > MAX_JSON_BYTES:
        raise ValueError(tr("{label} JSON 数据不能超过 {MAX_JSON_BYTES} 字节。", label=label, MAX_JSON_BYTES=MAX_JSON_BYTES))


def _validate_fields(values):
    for label, value in values.items():
        _validate_value(value, label)


# i18n: not-user-visible — prompt/tool-layer text.
def _require_strings(values):
    for label, value in values.items():
        if value is not None and not isinstance(value, str):
            raise ValueError(tr("{label} 必须为字符串。", label=label))


# i18n: not-user-visible — prompt/tool-layer text.
class ProjectReadingStore:
    def __init__(self, project_dir: Path):
        self.project_dir = Path(project_dir)
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.project_dir / "reading_notes.sqlite"
        self.db = connect_sqlite(self.path)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS domain_maps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic TEXT NOT NULL UNIQUE,
                overview TEXT NOT NULL DEFAULT '',
                subproblems_json TEXT NOT NULL DEFAULT '[]',
                glossary_json TEXT NOT NULL DEFAULT '[]',
                evolution_json TEXT NOT NULL DEFAULT '[]',
                experiment_norms_json TEXT NOT NULL DEFAULT '[]',
                frontier_summary TEXT NOT NULL DEFAULT '',
                reading_roadmap_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS paper_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                paper_key TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                authors TEXT NOT NULL DEFAULT '',
                year INTEGER,
                venue TEXT NOT NULL DEFAULT '',
                doi TEXT NOT NULL DEFAULT '',
                source_path TEXT NOT NULL DEFAULT '',
                species TEXT NOT NULL DEFAULT 'method',
                reading_stage TEXT NOT NULL DEFAULT 'deconstructed',
                position_in_field TEXT NOT NULL DEFAULT '',
                problem_solved TEXT NOT NULL DEFAULT '',
                author_insight TEXT NOT NULL DEFAULT '',
                method_mechanics TEXT NOT NULL DEFAULT '',
                experiment_setup TEXT NOT NULL DEFAULT '',
                achieved_level TEXT NOT NULL DEFAULT '',
                limitations_and_takeaways TEXT NOT NULL DEFAULT '',
                critique_json TEXT NOT NULL DEFAULT '{}',
                evidence_anchors_json TEXT NOT NULL DEFAULT '[]',
                linked_section_key TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS paper_notes_fts
                USING fts5(paper_key UNINDEXED, title, authors, venue, species, reading_stage,
                           position_in_field, problem_solved, author_insight, method_mechanics,
                           experiment_setup, achieved_level, limitations_and_takeaways,
                           critique, evidence_anchors, linked_section_key, tokenize='unicode61');
            CREATE VIRTUAL TABLE IF NOT EXISTS domain_maps_fts
                USING fts5(topic UNINDEXED, overview, subproblems, glossary, evolution,
                           experiment_norms, frontier_summary, reading_roadmap, tokenize='unicode61');
            """
        )
        self.db.commit()
        self._rebuild_fts_if_needed()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.db is not None:
            self.db.close()
            self.db = None

    def _rebuild_fts_if_needed(self):
        if self.db.execute("SELECT count(*) FROM paper_notes_fts").fetchone()[0] == 0:
            for row in self.db.execute("SELECT * FROM paper_notes"):
                self._index_paper(_decode(row))
        if self.db.execute("SELECT count(*) FROM domain_maps_fts").fetchone()[0] == 0:
            for row in self.db.execute("SELECT * FROM domain_maps"):
                self._index_map(_decode(row))
        self.db.commit()

    def _index_map(self, item: dict):
        self.db.execute("DELETE FROM domain_maps_fts WHERE topic=?", (item["topic"],))
        self.db.execute(
            "INSERT INTO domain_maps_fts VALUES (?,?,?,?,?,?,?,?)",
            (
                item["topic"],
                tokenize_for_fts(f"{item['topic']} {item['overview']}"),
                tokenize_for_fts(json.dumps(item["subproblems"], ensure_ascii=False)),
                tokenize_for_fts(json.dumps(item["glossary"], ensure_ascii=False)),
                tokenize_for_fts(json.dumps(item["evolution"], ensure_ascii=False)),
                tokenize_for_fts(json.dumps(item["experiment_norms"], ensure_ascii=False)),
                tokenize_for_fts(item["frontier_summary"]),
                tokenize_for_fts(json.dumps(item["reading_roadmap"], ensure_ascii=False)),
            ),
        )

    def _index_paper(self, item: dict):
        self.db.execute("DELETE FROM paper_notes_fts WHERE paper_key=?", (item["paper_key"],))
        text_values = [
            item["title"], item["authors"], item["venue"], item["species"],
            item["reading_stage"], item["position_in_field"], item["problem_solved"],
            item["author_insight"], item["method_mechanics"], item["experiment_setup"],
            item["achieved_level"], item["limitations_and_takeaways"],
            json.dumps(item["critique"], ensure_ascii=False),
            json.dumps(item["evidence_anchors"], ensure_ascii=False),
            item["linked_section_key"],
        ]
        self.db.execute(
            "INSERT INTO paper_notes_fts VALUES (" + ",".join("?" for _ in range(len(text_values) + 1)) + ")",
            [item["paper_key"], *(tokenize_for_fts(str(value)) for value in text_values)],
        )

    def upsert_domain_map(self, topic: str, *, overview="", subproblems=None, glossary=None,
                          evolution=None, experiment_norms=None, frontier_summary="",
                          reading_roadmap=None) -> dict:
        if not isinstance(topic, str):
            raise ValueError(tr("topic 必须为字符串。"))
        topic = topic.strip()
        if not topic:
            raise ValueError(tr("领域地图 topic 不能为空。"))
        if len(topic) > MAX_KEY_LENGTH:
            raise ValueError(tr("topic 长度不能超过 {MAX_KEY_LENGTH}。", MAX_KEY_LENGTH=MAX_KEY_LENGTH))
        values = {
            "overview": overview, "subproblems": subproblems, "glossary": glossary,
            "evolution": evolution, "experiment_norms": experiment_norms,
            "frontier_summary": frontier_summary, "reading_roadmap": reading_roadmap,
        }
        _require_strings({"overview": overview, "frontier_summary": frontier_summary})
        for label, value in values.items():
            if label not in {"overview", "frontier_summary"} and value is not None and not isinstance(value, list):
                raise ValueError(tr("{label} 必须为列表。", label=label))
        _validate_fields({"topic": topic, **values})
        now = utc_now()
        with transaction(self.db):
            old = self.db.execute("SELECT * FROM domain_maps WHERE topic=?", (topic,)).fetchone()
            if old:
                previous = _decode(old)
                values = {
                    key: (value if _filled(value) else previous[key])
                    for key, value in values.items()
                }
                self.db.execute(
                    """UPDATE domain_maps SET overview=?, subproblems_json=?, glossary_json=?,
                    evolution_json=?, experiment_norms_json=?, frontier_summary=?,
                    reading_roadmap_json=?, updated_at=? WHERE topic=?""",
                    (
                        values["overview"], _json_value(values["subproblems"]),
                        _json_value(values["glossary"]), _json_value(values["evolution"]),
                        _json_value(values["experiment_norms"]), values["frontier_summary"],
                        _json_value(values["reading_roadmap"]), now, topic,
                    ),
                )
            else:
                self.db.execute(
                    """INSERT INTO domain_maps
                    (topic,overview,subproblems_json,glossary_json,evolution_json,
                     experiment_norms_json,frontier_summary,reading_roadmap_json,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        topic, values["overview"] or "", _json_value(values["subproblems"]),
                        _json_value(values["glossary"]), _json_value(values["evolution"]),
                        _json_value(values["experiment_norms"]), values["frontier_summary"] or "",
                        _json_value(values["reading_roadmap"]), now, now,
                    ),
                )
            item = _decode(self.db.execute("SELECT * FROM domain_maps WHERE topic=?", (topic,)).fetchone())
            self._index_map(item)
        return item

    def list_domain_maps(self) -> list[dict]:
        return [_decode(row) for row in self.db.execute("SELECT * FROM domain_maps ORDER BY updated_at DESC, id DESC")]

    def delete_domain_map(self, map_id: int) -> bool:
        with transaction(self.db):
            row = self.db.execute("SELECT topic FROM domain_maps WHERE id=?", (int(map_id),)).fetchone()
            if row is None:
                return False
            self.db.execute("DELETE FROM domain_maps WHERE id=?", (int(map_id),))
            self.db.execute("DELETE FROM domain_maps_fts WHERE topic=?", (row["topic"],))
            return True

    def upsert_paper_note(self, paper_key: str, *, title="", authors="", year=None, venue="", doi="",
                          source_path="", species="", reading_stage="", position_in_field="",
                          problem_solved="", author_insight="", method_mechanics="",
                          experiment_setup="", achieved_level="", limitations_and_takeaways="",
                          critique=None, evidence_anchors=None, linked_section_key="") -> dict:
        if not isinstance(paper_key, str):
            raise ValueError(tr("paper_key 必须为字符串。"))
        paper_key = paper_key.strip()
        if not paper_key:
            raise ValueError(tr("paper_key 不能为空。"))
        if len(paper_key) > MAX_KEY_LENGTH:
            raise ValueError(tr("paper_key 长度不能超过 {MAX_KEY_LENGTH}。", MAX_KEY_LENGTH=MAX_KEY_LENGTH))
        if species and species not in SPECIES:
            raise ValueError(tr("species 必须为 method、mechanism、hybrid 或 survey。"))
        if reading_stage and reading_stage not in STAGES:
            raise ValueError(tr("reading_stage 必须为 triaged、deconstructed 或 critiqued。"))
        _require_strings({
            "title": title, "authors": authors, "venue": venue, "doi": doi,
            "source_path": source_path, "position_in_field": position_in_field,
            "problem_solved": problem_solved, "author_insight": author_insight,
            "method_mechanics": method_mechanics, "experiment_setup": experiment_setup,
            "achieved_level": achieved_level, "limitations_and_takeaways": limitations_and_takeaways,
            "linked_section_key": linked_section_key,
        })
        if year is not None and type(year) is not int:
            raise ValueError(tr("year 必须为整数。"))
        if critique is not None and not isinstance(critique, dict):
            raise ValueError(tr("critique 必须为对象。"))
        if evidence_anchors is not None and not isinstance(evidence_anchors, list):
            raise ValueError(tr("evidence_anchors 必须为列表。"))
        _validate_fields(locals())
        supplied = locals()
        now = utc_now()
        with transaction(self.db):
            old_row = self.db.execute("SELECT * FROM paper_notes WHERE paper_key=?", (paper_key,)).fetchone()
            old = _decode(old_row) if old_row else None
            if old:
                merged = {field: old.get(field) for field in PAPER_FIELDS}
                for field in PAPER_FIELDS:
                    value = supplied.get(field)
                    if field == "critique":
                        if isinstance(value, dict) and value:
                            merged[field] = {**(old.get(field) or {}), **value}
                    elif _filled(value):
                        merged[field] = value
                if STAGE_ORDER.get(merged["reading_stage"], 0) < STAGE_ORDER.get(old["reading_stage"], 0):
                    merged["reading_stage"] = old["reading_stage"]
                self.db.execute(
                    """UPDATE paper_notes SET title=?, authors=?, year=?, venue=?, doi=?, source_path=?,
                    species=?, reading_stage=?, position_in_field=?, problem_solved=?, author_insight=?,
                    method_mechanics=?, experiment_setup=?, achieved_level=?,
                    limitations_and_takeaways=?, critique_json=?, evidence_anchors_json=?,
                    linked_section_key=?, updated_at=? WHERE paper_key=?""",
                    (
                        merged["title"], merged["authors"], merged["year"], merged["venue"], merged["doi"],
                        merged["source_path"], merged["species"] or "method", merged["reading_stage"] or "deconstructed",
                        merged["position_in_field"], merged["problem_solved"], merged["author_insight"],
                        merged["method_mechanics"], merged["experiment_setup"], merged["achieved_level"],
                        merged["limitations_and_takeaways"], _json_value(merged["critique"] or {}),
                        _json_value(merged["evidence_anchors"]), merged["linked_section_key"], now, paper_key,
                    ),
                )
            else:
                if not str(title or "").strip():
                    raise ValueError(tr("新文献卡 title 不能为空。"))
                self.db.execute(
                    """INSERT INTO paper_notes
                    (paper_key,title,authors,year,venue,doi,source_path,species,reading_stage,
                     position_in_field,problem_solved,author_insight,method_mechanics,experiment_setup,
                     achieved_level,limitations_and_takeaways,critique_json,evidence_anchors_json,
                     linked_section_key,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        paper_key, title.strip(), authors or "", year, venue or "", doi or "", source_path or "",
                        species or "method", reading_stage or "deconstructed", position_in_field or "",
                        problem_solved or "", author_insight or "", method_mechanics or "",
                        experiment_setup or "", achieved_level or "", limitations_and_takeaways or "",
                        _json_value(critique or {}), _json_value(evidence_anchors), linked_section_key or "",
                        now, now,
                    ),
                )
            item = _decode(self.db.execute("SELECT * FROM paper_notes WHERE paper_key=?", (paper_key,)).fetchone())
            self._index_paper(item)
        return item

    def get_paper_note(self, paper_key: str) -> dict | None:
        return _decode(self.db.execute("SELECT * FROM paper_notes WHERE paper_key=?", (paper_key,)).fetchone())

    def list_paper_notes(self, *, species="", stage="", section_key="") -> list[dict]:
        clauses, params = [], []
        if species:
            clauses.append("species=?")
            params.append(species)
        if stage:
            clauses.append("reading_stage=?")
            params.append(stage)
        if section_key:
            clauses.append("linked_section_key=?")
            params.append(section_key)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        return [_decode(row) for row in self.db.execute(
            "SELECT * FROM paper_notes" + where + " ORDER BY updated_at DESC, id DESC", params
        )]

    def search_notes(self, query: str, *, species="", stage="", section_key="", limit=8) -> dict:
        query = str(query or "").strip()
        limit = max(1, min(int(limit), 100))
        filters = []
        params = []
        for column, value in (("species", species), ("reading_stage", stage), ("linked_section_key", section_key)):
            if value:
                filters.append(f"p.{column}=?")
                params.append(value)
        filter_sql = (" AND " + " AND ".join(filters)) if filters else ""
        maps = []
        papers = []
        if query:
            fts_query = build_fts_query(query)
            if fts_query:
                maps = [
                    _decode(row) for row in self.db.execute(
                        """SELECT m.* FROM domain_maps m JOIN domain_maps_fts f ON f.topic=m.topic
                        WHERE domain_maps_fts MATCH ? ORDER BY rank LIMIT ?""", (fts_query, limit)
                    )
                ]
                papers = [
                    _decode(row) for row in self.db.execute(
                        f"""SELECT p.* FROM paper_notes p JOIN paper_notes_fts f ON f.paper_key=p.paper_key
                        WHERE paper_notes_fts MATCH ?{filter_sql}
                        ORDER BY rank LIMIT ?""",
                        [fts_query, *params, limit],
                    )
                ]
        else:
            maps = self.list_domain_maps()[:limit]
            papers = self.list_paper_notes(species=species, stage=stage, section_key=section_key)[:limit]
        return {"domain_maps": maps, "paper_notes": papers}

    def delete_paper_note(self, paper_key: str) -> bool:
        with transaction(self.db):
            exists = self.db.execute("SELECT 1 FROM paper_notes WHERE paper_key=?", (paper_key,)).fetchone()
            if exists is None:
                return False
            self.db.execute("DELETE FROM paper_notes WHERE paper_key=?", (paper_key,))
            self.db.execute("DELETE FROM paper_notes_fts WHERE paper_key=?", (paper_key,))
            return True

    def export_state(self) -> dict:
        maps = self.list_domain_maps()
        papers = self.list_paper_notes()
        by_species = {}
        by_stage = {}
        for paper in papers:
            by_species[paper["species"]] = by_species.get(paper["species"], 0) + 1
            by_stage[paper["reading_stage"]] = by_stage.get(paper["reading_stage"], 0) + 1
        return {
            "domain_maps": maps,
            "paper_notes": papers,
            "stats": {
                "maps": len(maps), "papers": len(papers),
                "by_species": by_species, "by_stage": by_stage,
            },
        }


def open_reading_store(data_root: Path, project_id: str) -> ProjectReadingStore:
    project_id = identifier(project_id)
    return ProjectReadingStore(Path(data_root) / "writing" / project_id)
