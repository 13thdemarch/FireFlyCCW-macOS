"""Qt WebChannel bridge for the active project's literature reading store."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

from PySide6.QtCore import Q_ARG, QMetaObject, QObject, Qt, Signal, Slot
from shiboken6 import isValid

from fireflyccw.memory.writing_ledger import open_writing_ledger

from .reading_store import open_reading_store
from ..i18n import tr


class ReadingBridge(QObject):
    changed = Signal(str)

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner

    @staticmethod
    def _json(value):
        return json.dumps(value, ensure_ascii=False)

    @classmethod
    def _ok(cls, **payload):
        return cls._json({"ok": True, **payload})

    @classmethod
    def _error(cls, error):
        return cls._json({"ok": False, "error": tr(str(error))})

    def _project(self):
        if getattr(self.owner, "mode", None) != "writing":
            return None
        project_id = getattr(self.owner, "active_project", None)
        if not project_id:
            return None
        self.owner.store.get_project(project_id)
        return project_id

    @Slot(str)
    def notify_updated(self, kind="reading"):
        if not isValid(self):
            return
        value = str(kind or "reading")
        if value.startswith("{"):
            value = "reading"
        self.changed.emit("reading" if value not in {"writing", "context"} else value)

    def _notify_from_worker(self, kind):
        if isValid(self):
            QMetaObject.invokeMethod(
                self, "notify_updated", Qt.ConnectionType.QueuedConnection, Q_ARG(str, kind),
            )

    @Slot(result=str)
    def readingState(self):
        store = None
        try:
            project_id = self._project()
            if not project_id:
                return self._ok(project_id="", project_name="", state=None)
            project = self.owner.store.get_project(project_id)
            store = open_reading_store(self.owner.root, project_id)
            return self._ok(
                project_id=project_id, project_name=project.get("name", project_id),
                state=store.export_state(),
            )
        except (OSError, ValueError, sqlite3.Error) as error:
            return self._error(error)
        finally:
            if store:
                store.close()

    @Slot(int, result=str)
    def deleteDomainMap(self, map_id: int):
        store = None
        try:
            project_id = self._project()
            if not project_id:
                return self._ok(project_id="", deleted=False)
            store = open_reading_store(self.owner.root, project_id)
            deleted = store.delete_domain_map(map_id)
            if deleted:
                self.changed.emit("reading")
            return self._ok(project_id=project_id, deleted=deleted)
        except (OSError, ValueError, sqlite3.Error) as error:
            return self._error(error)
        finally:
            if store:
                store.close()

    @Slot(str, result=str)
    def deletePaperNote(self, paper_key: str):
        store = None
        try:
            project_id = self._project()
            if not project_id:
                return self._ok(project_id="", deleted=False)
            store = open_reading_store(self.owner.root, project_id)
            deleted = store.delete_paper_note(paper_key)
            if deleted:
                self.changed.emit("reading")
            return self._ok(project_id=project_id, deleted=deleted)
        except (OSError, ValueError, sqlite3.Error) as error:
            return self._error(error)
        finally:
            if store:
                store.close()

    @Slot(str, str, str, result=str)
    def promotePaperNote(self, paper_key: str, target_type: str, payload_json: str):
        reading = ledger = None
        try:
            project_id = self._project()
            if not project_id:
                return self._ok(project_id="", promoted=False)
            payload = json.loads(payload_json or "{}")
            if not isinstance(payload, dict):
                raise ValueError(tr("payload 必须为 JSON 对象。"))
            reading = open_reading_store(self.owner.root, project_id)
            note = reading.get_paper_note(paper_key)
            if note is None:
                raise ValueError(tr("指定 paper_key 的文献卡不存在。"))
            ledger = open_writing_ledger(self.owner.root, project_id)
            if target_type == "term":
                item = ledger.upsert_term(
                    payload.get("canonical_term") or note["title"],
                    symbol=payload.get("symbol", ""),
                    definition=payload.get("definition") or note["author_insight"] or note["problem_solved"],
                )
            elif target_type == "fact":
                item = ledger.upsert_locked_fact(
                    payload.get("fact_key") or paper_key,
                    payload.get("value_text") or note["achieved_level"] or note["experiment_setup"] or note["title"],
                    unit_or_scope=payload.get("unit_or_scope", ""),
                )
            elif target_type == "claim":
                item = ledger.add_claim(
                    payload.get("claim_text") or note["problem_solved"] or note["author_insight"] or note["title"],
                    epistemic_type=payload.get("epistemic_type", "paper_evidence"),
                    qualifiers=payload.get("qualifiers", ""),
                )
            elif target_type == "gap":
                item = ledger.add_open_gap(
                    payload.get("section_key") or note["linked_section_key"] or "",
                    payload.get("gap_type", "argument"),
                    payload.get("description") or note["limitations_and_takeaways"] or note["problem_solved"] or note["title"],
                    source_ref=paper_key,
                )
            else:
                raise ValueError(tr("target_type 必须为 term、fact、claim 或 gap。"))
            if getattr(self.owner, "memory_bridge", None):
                self.owner.memory_bridge.notify_updated("writing")
            self.changed.emit("writing")
            return self._ok(project_id=project_id, promoted=True, item=item)
        except (OSError, ValueError, TypeError, json.JSONDecodeError, sqlite3.Error) as error:
            return self._error(error)
        finally:
            if reading:
                reading.close()
            if ledger:
                ledger.close()
