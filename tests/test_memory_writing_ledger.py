import json
from unittest.mock import patch

import pytest

from fireflyccw.memory.core import build_fts_query, estimate_tokens
from fireflyccw.memory.writing_ledger import CharterLockedError, open_writing_ledger


@pytest.fixture
def ledger(tmp_path):
    store = open_writing_ledger(tmp_path, "paper-a")
    yield store
    store.close()


def test_project_physical_isolation(tmp_path, ledger):
    other = open_writing_ledger(tmp_path, "paper-b")
    try:
        ledger.upsert_section("s1", title="项目甲")
        assert ledger.path == tmp_path / "writing" / "paper-a" / "writing_memory.sqlite"
        assert other.path != ledger.path
        assert other.list_sections() == []
        assert len(ledger.db.execute("PRAGMA database_list").fetchall()) == 1
        assert not ledger.db.execute(
            "SELECT name FROM sqlite_master WHERE name='memory_nodes'"
        ).fetchall()
    finally:
        other.close()


@pytest.mark.parametrize("project_id", ["", "..", "../escape", "a/b"])
def test_invalid_project_paths(tmp_path, project_id):
    with pytest.raises(ValueError):
        open_writing_ledger(tmp_path, project_id)


def test_charter_lock_and_list_snapshots(ledger):
    old = ledger.update_charter(
        actor="user", core_thesis="睡眠研究", scope_in=[" 样本分析 "],
        scope_out=["玄学"], locked_rules=["不得编造"], locked=True,
    )
    for changes in ({"core_thesis": "新方向"}, {"locked": False}):
        with pytest.raises(CharterLockedError):
            ledger.update_charter(**changes)
    assert ledger.get_charter() == old
    new = ledger.update_charter(actor="user", core_thesis="睡眠与写作", reason="明确问题")
    history = ledger.charter_history()
    assert [h["charter"]["version"] for h in history] == [old["version"], new["version"]]
    for item in history:
        assert item["charter"]["scope_in"] == ["样本分析"]
        assert item["charter"]["scope_out"] == ["玄学"]
        assert item["charter"]["locked_rules"] == ["不得编造"]
    raw = ledger.db.execute("SELECT charter_json FROM charter_history ORDER BY id LIMIT 1").fetchone()[0]
    assert isinstance(json.loads(raw)["scope_in"], list)
    assert history[-1]["reason"] == "明确问题"
    assert history[-1]["actor"] == "user"


@pytest.mark.parametrize("field", ["scope_in", "scope_out", "locked_rules"])
@pytest.mark.parametrize("invalid", [{"x": "y"}, [3], "不是列表"])
def test_charter_validates_string_lists_atomically(ledger, field, invalid):
    before = ledger.get_charter()
    with pytest.raises(ValueError):
        ledger.update_charter(**{field: invalid})
    assert ledger.get_charter() == before
    assert ledger.charter_history() == []


@pytest.mark.parametrize("changes", [
    {"symbol": "M"}, {"definition": "另一含义"}, {"aliases_forbidden": ["旧称"]},
    {"locked": False}, {"first_section": "s2"},
])
def test_locked_terms_reject_agent_allow_user(ledger, changes):
    fields = dict(symbol="N", definition="样本总数", aliases_forbidden=["旧术语"],
                  first_section="s1", locked=True)
    old = ledger.upsert_term("样本量", **fields)
    assert ledger.upsert_term("样本量", actor="agent", **fields)["id"] == old["id"]
    with pytest.raises(CharterLockedError):
        ledger.upsert_term("样本量", actor="agent", **(fields | changes))
    updated = ledger.upsert_term("样本量", actor="user", **(fields | changes))
    for key, value in changes.items():
        assert updated[key] == value
    assert updated["id"] == old["id"]


def test_term_actor_validation_and_unlocked_updates(ledger):
    ledger.upsert_term("样本量", definition="初稿")
    assert ledger.upsert_term("样本量", definition="修订")["definition"] == "修订"
    with pytest.raises(ValueError):
        ledger.upsert_term("样本量", actor="system")


def test_sections_gaps_and_draft_index_refresh(ledger):
    ledger.upsert_section("s2", order_index=2, title="结果")
    ledger.upsert_section("s1", order_index=1, title="方法", written_summary="obsoleteword",
                          required_points=["采样"], planned_evidence=["问卷"])
    gap = ledger.add_open_gap("s1", "data", "补充样本来源", source_ref="访谈记录")
    assert isinstance(gap["id"], int)
    assert gap["resolved_at"] is None
    assert ledger.list_open_gaps(section_key="s1") == [gap]
    assert ledger.db.execute(
        "SELECT item_id FROM ledger_fts WHERE ledger_fts MATCH ?", (build_fts_query("访谈记录"),)
    ).fetchone()["item_id"] == str(gap["id"])
    drafted = ledger.mark_section_drafted(
        "s1", doc_path="paper.docx", doc_hash="hash-a", written_summary="新增招募流程",
        doc_anchor="方法",
    )
    assert drafted["status"] == "drafted"
    assert drafted["doc_anchor"] == "方法"
    assert drafted["needs_verify"] == 0
    assert [s["section_key"] for s in ledger.list_sections()] == ["s1", "s2"]
    rows = ledger.db.execute(
        "SELECT item_id FROM ledger_fts WHERE ledger_fts MATCH ?", (build_fts_query("招募"),)
    ).fetchall()
    assert [r["item_id"] for r in rows] == ["s1"]
    assert not ledger.db.execute(
        "SELECT * FROM ledger_fts WHERE ledger_fts MATCH 'obsoleteword'"
    ).fetchall()
    assert ledger.db.execute("SELECT * FROM ledger_fts WHERE ledger_fts MATCH ?", (build_fts_query("采样"),)).fetchone()
    resolved = ledger.resolve_open_gap(gap["id"])
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"]
    assert ledger.list_open_gaps() == []
    assert ledger.list_open_gaps(include_resolved=True) == [resolved]


def test_section_keys_are_trimmed_and_project_level_gaps_are_allowed(ledger):
    section = ledger.upsert_section("  intro  ", title="引言")
    assert section["section_key"] == "intro"
    with pytest.raises(ValueError, match="章节不存在"):
        ledger.add_open_gap("unknown", "data", "补充材料")
    gap = ledger.add_open_gap("", "data", "项目级补充材料")
    assert gap["section_key"] == ""


def test_document_hash_marks_references_and_deduplicates_alerts(ledger):
    ledger.upsert_section("s1", title="方法")
    ledger.mark_section_drafted("s1", doc_path="paper.docx", doc_hash="old", written_summary="原摘要")
    claim = ledger.add_claim("研究结论", doc_path="paper.docx", doc_hash="old")
    fact = ledger.upsert_locked_fact("样本量", "120", numeric_value=120, doc_path="paper.docx", doc_hash="old")
    untouched = ledger.add_claim("其他文档", doc_path="other.docx", doc_hash="old")
    assert ledger.sync_document_hash("paper.docx", "old")["alerts"] == []
    affected = ledger.sync_document_hash("paper.docx", "new")
    assert affected["sections"] == ["s1"]
    assert affected["claims"] == [claim["id"]]
    assert affected["locked_facts"] == [fact["id"]]
    assert len(affected["alerts"]) == 3
    assert all(isinstance(i, int) for i in affected["alerts"])
    assert ledger.sync_document_hash("paper.docx", "new")["alerts"] == affected["alerts"]
    assert len(ledger.list_alerts()) == 3
    section = ledger.list_sections()[0]
    assert section["status"] == "needs_revision" and section["needs_verify"] == 1
    assert section["doc_hash"] == "old" and section["written_summary"] == "原摘要"
    rows = {r["id"]: dict(r) for r in ledger.db.execute("SELECT * FROM claims_ledger")}
    assert rows[claim["id"]]["status"] == "needs_verify"
    assert rows[untouched["id"]]["status"] == "active"
    row = ledger.db.execute("SELECT * FROM locked_facts").fetchone()
    assert row["needs_verify"] == 1 and row["doc_hash"] == "old"
    assert ledger.audit_text("样本量为999") == []


def test_reused_stale_alert_updates_evidence_and_timestamp(ledger):
    ledger.upsert_section("intro", title="引言")
    ledger.mark_section_drafted("intro", doc_path="paper.md", doc_hash="old", written_summary="摘要")
    with patch("fireflyccw.memory.writing_ledger.utc_now", side_effect=[
        "2026-12-01T00:00:00Z", "2026-12-02T00:00:00Z",
        "2026-12-03T00:00:00Z", "2026-12-04T00:00:00Z",
    ]):
        first = ledger.sync_document_hash("paper.md", "new")
        second = ledger.sync_document_hash("paper.md", "newer")
    assert first["alerts"] == second["alerts"]
    row = ledger.db.execute("SELECT evidence_json,updated_at FROM consistency_alerts").fetchone()
    assert json.loads(row["evidence_json"])["new_hash"] == "newer"
    assert row["updated_at"] == "2026-12-04T00:00:00Z"


@pytest.mark.parametrize("alias,text,hit", [
    ("旧术语", "本文采用了旧术语进行分析", True),
    ("old term", "We used OLD TERM.", True),
    ("old", "folder oldish _old old2", False),
    ("old", "采用old进行分析", True),
    ("旧term", "本文旧term进行分析", True),
    ("旧term", "本文旧termX进行分析", False),
    ("term旧", "本文TERM旧进行分析", True),
    ("term旧", "Xterm旧", False),
])
def test_forbidden_term_boundaries(ledger, alias, text, hit):
    ledger.upsert_term("规范术语", aliases_forbidden=[alias])
    alerts = ledger.audit_text(text)
    assert bool(alerts) is hit
    if hit:
        assert alerts[0]["category"] == "glossary"


@pytest.mark.parametrize("text", [
    "第 3 章中样本量 N=120",
    "图2、表1、Section 3、Table 2、Figure 1 中样本量为120",
    "样本量见第3章，N=120",
    "样本量见图2，N=120",
    "样本量见表1，N=120",
    "样本量见Section 3，N=120",
    "样本量见Table 2，N=120",
    "样本量见Figure 1，N=120",
    "样本量为120，年龄为30",
    "120。样本量暂无记录。第3章另议。",
    "样本量。年龄为30",
])
def test_metric_does_not_confuse_ordinals_or_unrelated_values(ledger, text):
    ledger.upsert_locked_fact("样本量", "120", numeric_value=120)
    assert ledger.audit_text(text) == []


@pytest.mark.parametrize("text,found", [
    ("第 3 章中样本量 N=130", "130"),
    ("样本量为130", "130"),
    ("样本量是130", "130"),
    ("样本量约130", "130"),
    ("样本量达130", "130"),
    ("样本量：130", "130"),
    ("样本量(130)", "130"),
    ("样本量（130）", "130"),
    ("样本量 130", "130"),
    ("样本量见图2，N=130", "130"),
    ("样本量为120；样本量为130", "130"),
])
def test_metric_conflicts_each_fact_mention(ledger, text, found):
    ledger.upsert_locked_fact("样本量", "120", numeric_value=120)
    alerts = ledger.audit_text(text)
    assert len(alerts) == 1
    assert alerts[0]["category"] == "metric_conflict"
    assert alerts[0]["evidence"]["found"].strip() == found
    assert text[alerts[0]["evidence"]["position"]:].startswith(found)


@pytest.mark.parametrize("raw,value", [("-1.5", -1.5), ("1,200", 1200), ("1.2e3", 1200), ("12.5%", 12.5)])
def test_numeric_formats(ledger, raw, value):
    ledger.upsert_locked_fact("指标", raw, numeric_value=value)
    assert ledger.audit_text(f"指标为{raw}") == []
    assert len(ledger.audit_text("指标为9999")) == 1


def test_regression_charter_drift_and_current_alert_deduplication(ledger):
    ledger.update_charter(scope_out=["占星术"])
    ledger.record_revision_decision("删除因果假设", forbidden_regression="熬夜必然提高成绩")
    text = "占星术表明熬夜必然提高成绩"
    first = ledger.audit_text(text, section_key="s1", doc_path="paper.docx")
    assert {a["category"] for a in first} == {"regression", "charter_drift"}
    assert ledger.audit_text(text, section_key="s1", doc_path="paper.docx") == first
    assert len(ledger.list_alerts()) == 2
    assert ledger.audit_text("无规则命中", section_key="s1", doc_path="paper.docx") == []
    with ledger.db:
        ledger.db.execute("UPDATE consistency_alerts SET status='acknowledged' WHERE id=?", (first[0]["id"],))
        ledger.db.execute("UPDATE consistency_alerts SET status='resolved' WHERE id=?", (first[1]["id"],))
    again = ledger.audit_text(text, section_key="s1", doc_path="paper.docx")
    assert len(again) == 1
    assert again[0]["id"] not in {a["id"] for a in first}
    assert len(ledger.list_alerts()) == 3


def test_alert_reports_whether_inserted(ledger):
    with ledger.db:
        first_id, is_new = ledger._alert("high", "regression", "重复告警")
        assert is_new is True
        repeated_id, is_new = ledger._alert("high", "regression", "重复告警")
        assert repeated_id == first_id and is_new is False


def test_anchor_header_budget_boundary(ledger):
    ledger.update_charter(core_thesis="核心", locked_rules=["必须完整保留"], locked=True)
    anchor = ledger.render_control_brief()
    assert anchor.startswith("【方向锚】\n")
    budget = estimate_tokens(anchor)
    assert ledger.render_control_brief(max_tokens=budget) == anchor
    with pytest.raises(ValueError, match="方向锚"):
        ledger.render_control_brief(max_tokens=budget - 1)


def test_brief_prioritizes_anchor_and_gaps_over_large_progress(ledger):
    ledger.update_charter(core_thesis="睡眠研究", locked_rules=["不得编造"])
    anchor = ledger.render_control_brief()
    ledger.upsert_section("s1", title="方法")
    ledger.add_open_gap("s1", "data", "必须补充样本")
    ledger.upsert_section("s1", title="很长章节标题" * 100)
    budget = estimate_tokens(anchor + "\n\n【待补项】\ns1 [data] 必须补充样本")
    brief = ledger.render_control_brief(max_tokens=budget)
    assert brief.startswith(anchor)
    assert "必须补充样本" in brief
    assert estimate_tokens(brief) <= budget


def test_brief_fts_displays_readable_registered_text(ledger):
    ledger.upsert_section("s1", title="方法", written_summary="新增招募流程")
    ledger.add_open_gap("s1", "method", "招募来源待核查")
    ledger.upsert_term("招募", definition="纳入参与者")
    ledger.add_claim("招募采用随机抽样")
    ledger.upsert_locked_fact("招募人数", "120")
    ledger.record_revision_decision("招募方式调整")
    brief = ledger.render_control_brief("招募")
    related = brief.split("【相关登记】", 1)[1]
    for text in ("新增招募流程", "招募来源待核查", "纳入参与者", "招募采用随机抽样", "招募人数", "招募方式调整"):
        assert text in related
    assert "section:s1" not in related


def test_brief_fts_batches_item_fetches_and_uses_fullwidth_separator(ledger):
    ledger.upsert_section("s1", title="方法", written_summary="招募流程")
    ledger.add_open_gap("s1", "method", "招募来源")
    ledger.upsert_term("招募", definition="纳入参与者")
    ledger.add_claim("招募采用随机抽样")
    ledger.upsert_locked_fact("招募人数", "120")
    ledger.record_revision_decision("招募方式调整", rationale="样本变化")
    traced = []
    ledger.db.set_trace_callback(traced.append)
    try:
        brief = ledger.render_control_brief("招募")
    finally:
        ledger.db.set_trace_callback(None)
    assert "；" in brief.split("【相关登记】", 1)[1]
    fetches = [sql for sql in traced if "SELECT * FROM" in sql and " IN (" in sql]
    assert len(fetches) <= 6


def test_export_all_registers_and_statistics(ledger):
    ledger.update_charter(core_thesis="研究", actor="user")
    ledger.upsert_section("z", order_index=2, title="末章")
    ledger.upsert_section("b", order_index=1, title="方法乙")
    ledger.upsert_section("a", order_index=1, title="方法甲")
    ledger.add_open_gap("a", "citation", "补充引用")
    ledger.upsert_term("规范", aliases_forbidden=["旧名"])
    ledger.add_claim("假设")
    ledger.upsert_locked_fact("总量", "120", numeric_value=120)
    ledger.record_revision_decision("删除旧假设")
    ledger.audit_text("旧名")
    state = ledger.export_state()
    assert state["charter"] == ledger.get_charter()
    assert [s["section_key"] for s in state["sections"]] == ["a", "b", "z"]
    assert state["glossary"][0]["aliases_forbidden"] == ["旧名"]
    for key in ("sections", "open_gaps", "glossary", "claims", "locked_facts", "decisions", "alerts"):
        assert state["stats"][key] == len(state[key])
        assert state[key]
    assert state["charter_history"] == ledger.charter_history()
    assert state["cursors"] == []
