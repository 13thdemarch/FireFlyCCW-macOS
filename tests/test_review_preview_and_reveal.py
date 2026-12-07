import json
import os
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QThreadPool
from PySide6.QtWidgets import QApplication

from fireflyccw.conversation import window as window_module
from fireflyccw.conversation.window import ConversationBridge
from fireflyccw.review.bridge import ReviewBridge


@pytest.fixture(scope="module")
def app():
    application = QApplication.instance() or QApplication([])
    application.setQuitOnLastWindowClosed(False)
    return application


@pytest.fixture
def bridge(tmp_path, app):
    value = ConversationBridge(None, root=tmp_path / "data")
    value.review_bridge = ReviewBridge(value, value)
    yield value
    value.review_bridge.timer.stop()
    value.stop_memory()
    QThreadPool.globalInstance().waitForDone()
    value.store.close()
    value.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def make_project(bridge, mode, workspace=None):
    project = bridge.store.create_project(
        name=f"{mode}-project", mode=mode, workspace_path=workspace,
    )
    bridge.mode = mode
    bridge.active_projects[mode] = project["id"]
    bridge.active[mode] = bridge.store.create(mode, project_id=project["id"])
    return project


def make_run(review, path):
    store = review.store(review.project())
    run_id = store.begin_run("测试请求")
    target = store.files_root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed", encoding="utf-8")
    return store.finish_run(run_id)["id"]


@pytest.mark.parametrize("mode", ["code", "writing"])
def test_open_file_switches_history_run_and_emits(bridge, tmp_path, mode):
    workspace = tmp_path / f"{mode}-workspace"
    workspace.mkdir()
    make_project(bridge, mode, workspace)
    review = bridge.review_bridge
    first = make_run(review, "src/old.py")
    second = make_run(review, "src/new.py")
    changed = []
    review.changed.connect(lambda: changed.append(True))

    payload = json.loads(review.openFile(first, "src/old.py"))

    assert payload["run"]["id"] == first
    assert payload["selected_path"] == "src/old.py"
    assert review.selected_runs[bridge.active_project] == first
    assert changed
    assert review.openFile(second, "src/new.py")
    assert json.loads(review.snapshot())["run"]["id"] == second


def test_reveal_paths_and_file_manager(bridge, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    make_project(bridge, "code", workspace)
    source = workspace / "src" / "app.py"
    source.parent.mkdir()
    source.write_text("print('ok')", encoding="utf-8")
    chinese = workspace / "中文文件.txt"
    chinese.write_text("内容", encoding="utf-8")

    def can(payload):
        return json.loads(bridge.canRevealFile(json.dumps(payload, ensure_ascii=False)))

    for path in ("src/app.py", "/src/app.py", "src/app.py:42:10", "中文文件.txt", str(source)):
        expected_label = "app.py" if "app.py" in path else Path(path).name
        result = can({"kind": "workspace", "path": path})
        assert result == {
            "ok": True, "exists": True, "is_dir": False,
            "fallback_parent": False, "label": expected_label,
        }

    with patch.object(window_module, "_reveal_local_path", return_value=True) as reveal:
        result = json.loads(bridge.revealInFileManager(json.dumps({
            "kind": "workspace", "path": "src/app.py",
        })))
    assert result == {"ok": True, "label": "app.py", "fallback_parent": False}
    reveal.assert_called_once_with(source.resolve())


def test_reveal_figure_attachment_and_deleted_fallback(bridge, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    make_project(bridge, "code", workspace)
    figure_id = "a" * 32 + ".png"
    (bridge.root / "figures").mkdir(parents=True)
    (bridge.root / "figures" / figure_id).write_bytes(b"\x89PNG\r\n\x1a\n")
    attachment = bridge.store.add_attachment_bytes(
        bridge.active["code"], "附件.txt", b"attachment",
    )

    figure = json.loads(bridge.canRevealFile(json.dumps({
        "kind": "figure", "path": f"firefly-figure://{figure_id}",
    })))
    assert figure["ok"] and figure["label"] == figure_id
    figure_by_id = json.loads(bridge.canRevealFile(json.dumps({
        "kind": "figure", "figure_id": figure_id,
    })))
    assert figure_by_id["ok"]

    attached = json.loads(bridge.canRevealFile(json.dumps({
        "kind": "attachment", "attachment_id": attachment["id"],
        "conversation_id": bridge.active["code"],
    })))
    assert attached["ok"] and attached["label"] == "附件.txt"

    deleted = workspace / "deleted" / "missing.txt"
    deleted.parent.mkdir()
    deleted_result = json.loads(bridge.canRevealFile(json.dumps({
        "kind": "workspace", "path": "deleted/missing.txt",
    })))
    assert deleted_result["ok"] and deleted_result["fallback_parent"]
    auto_result = json.loads(bridge.canRevealFile(json.dumps({
        "kind": "auto", "path": "deleted/missing.txt",
    })))
    assert not auto_result["ok"]


def test_reveal_rejects_unsafe_paths_and_links(bridge, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    make_project(bridge, "code", workspace)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside", encoding="utf-8")

    def rejected(payload):
        result = json.loads(bridge.canRevealFile(json.dumps(payload)))
        assert result["ok"] is False

    rejected({"kind": "workspace", "path": "../outside.txt"})
    rejected({"kind": "workspace", "path": r"C:\Windows\System32\cmd.exe"})
    rejected({"kind": "workspace", "path": "http://example.com/a.txt"})
    rejected({"kind": "figure", "figure_id": "bad.png"})
    rejected({"kind": "workspace", "path": str(outside)})
    rejected({"kind": "auto", "path": "/"})
    rejected({"kind": "auto", "path": "."})
    rejected({"kind": "other", "path": "missing.txt"})
    assert json.loads(bridge.canRevealFile("[]"))["error"] == "参数格式无效。"

    link = workspace / "escape"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不支持创建符号链接")
    rejected({"kind": "workspace", "path": "escape/outside.txt"})


def test_reveal_uses_windows_explorer_selection(bridge, tmp_path):
    target = tmp_path / "中文.txt"
    target.write_text("x", encoding="utf-8")
    with patch.object(window_module.sys, "platform", "win32"), \
         patch.object(window_module.os, "name", "nt"), \
         patch.object(window_module.QProcess, "startDetached", return_value=True) as start:
        assert window_module._reveal_local_path(target)
    start.assert_called_once_with(
        "explorer.exe", ["/select,", os.path.normpath(str(target))],
    )
