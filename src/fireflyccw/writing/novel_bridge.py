"""Qt WebChannel access to the active project's novel bible."""

from __future__ import annotations

import json
import sqlite3

from PySide6.QtCore import Q_ARG, QMetaObject, QObject, QThread, Qt, Signal, Slot
from shiboken6 import isValid

from .novel_store import open_novel_store
from ..i18n import tr


class NovelBridge(QObject):
    changed = Signal(str)

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner

    @Slot(str)
    def notify_updated(self, kind="novel"):
        if not isValid(self):
            return
        if QThread.currentThread() != self.thread():
            self._notify_from_worker(kind)
            return
        self.changed.emit("novel")

    def _notify_from_worker(self, kind="novel"):
        if isValid(self):
            QMetaObject.invokeMethod(
                self, "notify_updated", Qt.ConnectionType.QueuedConnection, Q_ARG(str, kind),
            )

    def _run(self, operation, *, mutation=False):
        try:
            project_id = getattr(self.owner, "active_project", None)
            if getattr(self.owner, "mode", None) != "writing" or not project_id:
                if mutation:
                    raise ValueError(tr("请先选择写作项目。"))
                result = {"ok": True, "project_id": "", "project_name": "", "state": None}
            else:
                project = self.owner.store.get_project(project_id)
                with open_novel_store(self.owner.root, project_id) as store:
                    result = {"ok": True, "project_id": project_id,
                              "project_name": project.get("name", project_id), **operation(store)}
                if mutation:
                    self.notify_updated()
            return json.dumps(result, ensure_ascii=False)
        except (OSError, ValueError, TypeError, sqlite3.Error) as error:
            return json.dumps({"ok": False, "error": tr(str(error))}, ensure_ascii=False)

    @staticmethod
    def _payload(payload_json):
        payload = json.loads(payload_json)
        if not isinstance(payload, dict):
            raise ValueError(tr("payload 必须为 JSON 对象。"))
        return payload

    @Slot(result=str)
    def novelState(self):
        return self._run(lambda store: {"state": store.export_state()})

    @Slot(str, result=str)
    def saveStoryBible(self, payload_json):
        return self._run(lambda store: {
            "story_bible": store.upsert_story_bible(**self._payload(payload_json)),
        }, mutation=True)

    @Slot(str, result=str)
    def saveCharacter(self, payload_json):
        return self._run(lambda store: {
            "character": store.upsert_character(**self._payload(payload_json)),
        }, mutation=True)

    @Slot(str, result=str)
    def deleteCharacter(self, char_key):
        return self._run(lambda store: {"deleted": store.delete_character(char_key)}, mutation=True)

    @Slot(str, result=str)
    def savePlotThread(self, payload_json):
        return self._run(lambda store: {
            "plot_thread": store.upsert_plot_thread(**self._payload(payload_json)),
        }, mutation=True)

    @Slot(int, str, result=str)
    def setPlotThreadStatus(self, thread_id, status):
        return self._run(lambda store: {
            "plot_thread": store.set_plot_thread_status(thread_id, status),
        }, mutation=True)

    @Slot(int, result=str)
    def deletePlotThread(self, thread_id):
        return self._run(lambda store: {"deleted": store.delete_plot_thread(thread_id)}, mutation=True)

    @Slot(str, result=str)
    def saveChapterCard(self, payload_json):
        return self._run(lambda store: {
            "chapter_card": store.upsert_chapter_card(**self._payload(payload_json)),
        }, mutation=True)

    @Slot(str, result=str)
    def deleteChapterCard(self, chapter_key):
        return self._run(lambda store: {"deleted": store.delete_chapter_card(chapter_key)}, mutation=True)
