"""Agent tools for the current project's novel bible."""

from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.tools import tool

from .novel_store import open_novel_store

logger = logging.getLogger(__name__)


def novel_tools(data_root: Path, project_id: str, *, on_change=None) -> list:
    def run(operation, *, changed=True):
        try:
            with open_novel_store(data_root, project_id) as store:
                result = {"ok": True, **operation(store)}
        except Exception as error:
            logger.exception("Novel tool failed")
            return {"ok": False, "error": str(error)}
        if changed and on_change:
            on_change("novel")
        return result

    @tool
    def save_story_bible(title: str = "", genre: str = "", pov: str = "", tone_style: str = "",
                         premise: str = "", world_rules: str = "", style_taboos: str = "") -> dict:
        """增量保存故事总纲、视角、文风、核心卖点、世界观铁律与禁区；空字段不覆盖已有设定。"""
        return run(lambda store: {"story_bible": store.upsert_story_bible(
            title=title, genre=genre, pov=pov, tone_style=tone_style, premise=premise,
            world_rules=world_rules, style_taboos=style_taboos,
        )})

    @tool
    def save_character(char_key: str, name: str = "", role: str = "", personality: str = "",
                       speech_style: str = "", motivation: str = "", current_state: str = "",
                       knowledge_boundary: str = "", relationships: dict | list | None = None) -> dict:
        """增量保存人物卡；首次需 name，后续仅更新非空字段，保留口癖、当前状态和知情边界。"""
        return run(lambda store: {"character": store.upsert_character(
            char_key, name=name, role=role, personality=personality, speech_style=speech_style,
            motivation=motivation, current_state=current_state, knowledge_boundary=knowledge_boundary,
            relationships=relationships,
        )})

    @tool
    def save_plot_thread(thread_id: int | None = None, thread_type: str = "", title: str = "",
                         setup_chapter: str = "", payoff_chapter: str = "", status: str = "",
                         detail: str = "") -> dict:
        """保存伏笔/弧光/时间线；类型 foreshadowing/arc/timeline，状态 open/progressed/resolved。

        新建需 title，更新必须传已有 thread_id；未提供的类型和状态保持不变。
        """
        return run(lambda store: {"plot_thread": store.upsert_plot_thread(
            thread_id=thread_id, thread_type=thread_type, title=title, setup_chapter=setup_chapter,
            payoff_chapter=payoff_chapter, status=status, detail=detail,
        )})

    @tool
    def save_chapter_card(chapter_key: str, order_index: int | None = None, title: str = "",
                          pov_character: str = "", goal_conflict: str = "", beats: list | None = None,
                          hook: str = "", status: str = "", summary: str = "", doc_path: str = "") -> dict:
        """增量保存章节目标、场景节拍、信息差、钩子、摘要与文件路径；状态 planned/drafted/polished。

        首次需 title；beats 记录场景节拍与信息差变化，doc_path 仅记录实际已落盘文件路径。
        """
        return run(lambda store: {"chapter_card": store.upsert_chapter_card(
            chapter_key, order_index=order_index, title=title, pov_character=pov_character,
            goal_conflict=goal_conflict, beats=beats, hook=hook, status=status,
            summary=summary, doc_path=doc_path,
        )})

    @tool
    def query_novel_bible(query: str = "", kind: str = "", limit: int = 10) -> dict:
        """动笔前查询当前项目人物状态、知情边界、世界观铁律、伏笔和章节，防吃书与 OOC。

        kind 可空或 story_bible/characters/plot_threads/chapter_cards，query 可空以列出条目。
        """
        return run(lambda store: store.search_bible(query, kind=kind, limit=limit), changed=False)

    tools = [save_story_bible, save_character, save_plot_thread, save_chapter_card, query_novel_bible]
    for item in tools:
        item.handle_validation_error = lambda error: {"ok": False, "error": str(error)}
    return tools
