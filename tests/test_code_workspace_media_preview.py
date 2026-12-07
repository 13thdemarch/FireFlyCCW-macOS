import base64
from pathlib import Path

import pytest
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import fireflyccw.review.store as store_module
from fireflyccw.review.store import ReviewStore


@pytest.fixture(scope="module")
def app():
    if QApplication.instance() is None:
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    application = QApplication.instance() or QApplication([])
    application.setQuitOnLastWindowClosed(False)
    return application


def write_png(path: Path, width=8, height=6):
    image = QImage(width, height, QImage.Format.Format_RGBA8888)
    image.fill(0xFF33AA66)
    buffer = QBuffer()
    assert buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, "PNG")
    path.write_bytes(bytes(buffer.data()))
    buffer.close()


def write_svg(path: Path):
    path.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="12" height="8" viewBox="0 0 12 8">'
        '<rect width="12" height="8" fill="#336699"/></svg>',
        encoding="utf-8",
    )


def make_store(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    return repo, ReviewStore(tmp_path / "data", "repo", files_root=repo, mode="code")


def test_code_preview_files_and_tree_include_images(tmp_path, app, monkeypatch):
    repo, store = make_store(tmp_path)
    (repo / ".gitignore").write_text("ignored/\nignored.png\n", encoding="utf-8")
    (repo / "source.py").write_text("value = 1\n", encoding="utf-8")
    (repo / "binary.py").write_bytes(b"source\x00binary")
    png = repo / "image.png"
    write_png(png)
    write_svg(repo / "vector.svg")
    (repo / "ignored").mkdir()
    write_png(repo / "ignored" / "hidden.png")
    (repo / "ignored.png").write_bytes(b"ignored")
    monkeypatch.setattr(store_module, "CODE_MAX_IMAGE_BYTES", len(png.read_bytes()))
    (repo / "oversized.png").write_bytes(b"x" * (len(png.read_bytes()) + 1))

    files, truncated = store.preview_files()
    assert not truncated
    by_path = {item["path"]: item for item in files}
    assert {"source.py", "image.png", "vector.svg"} <= by_path.keys()
    assert "binary.py" not in by_path
    assert "ignored/hidden.png" not in by_path
    assert "ignored.png" not in by_path
    assert "oversized.png" not in by_path
    assert by_path["source.py"]["supported"] is True
    assert "kind" not in by_path["source.py"]
    for path in ("image.png", "vector.svg"):
        assert by_path[path]["supported"] is True
        assert by_path[path]["kind"] == "image"

    listed, _ = store.list_dir("")
    listed_by_path = {item["path"]: item for item in listed}
    assert listed_by_path["image.png"]["supported"] is True
    assert listed_by_path["vector.svg"]["supported"] is True
    assert listed_by_path["image.png"]["kind"] == "file"
    assert listed_by_path["vector.svg"]["kind"] == "file"

    tree_by_path = {item["path"]: item for item in store.list_tree()}
    assert tree_by_path["image.png"]["supported"] is True
    assert tree_by_path["vector.svg"]["supported"] is True
    assert tree_by_path["image.png"]["kind"] == "file"
    assert tree_by_path["vector.svg"]["kind"] == "file"


def test_code_run_snapshots_stay_text_only(tmp_path, app):
    repo, store = make_store(tmp_path)
    source = repo / "main.py"
    source.write_text("value = 1\n", encoding="utf-8")
    write_png(repo / "existing.png")
    run_id = store.begin_run("media preview")

    source.write_text("value = 2\n", encoding="utf-8")
    write_png(repo / "existing.png", width=12, height=9)
    write_png(repo / "new.png")
    (repo / "new.py").write_text("value = 3\n", encoding="utf-8")

    changes = store.scan_run(run_id)["changes"]
    assert {item["path"] for item in changes} == {"main.py", "new.py"}
    assert {item["path"] for item in store.finish_run(run_id)["changes"]} == {"main.py", "new.py"}


def test_code_image_and_text_previews(tmp_path, app, monkeypatch):
    repo, store = make_store(tmp_path)
    png = repo / "image.png"
    write_png(png, width=8, height=6)
    raw_png = png.read_bytes()
    svg = repo / "vector.svg"
    write_svg(svg)
    raw_svg = svg.read_bytes()
    source = repo / "source.py"
    source.write_bytes(b"print('ok')\n")

    png_preview = store.read_file_preview("image.png")
    decoded_png = base64.b64decode(png_preview["data_url"].split(",", 1)[1])
    assert png_preview["kind"] == "image"
    assert decoded_png.startswith(b"\x89PNG\r\n\x1a\n")
    assert png_preview["format"] == "png"
    assert png_preview["width"] == 8
    assert png_preview["height"] == 6
    assert png_preview["bytes"] == len(raw_png)
    assert png_preview["truncated"] is False
    assert png_preview["content"] == ""
    assert store.preview_document("image.png") == png_preview

    svg_preview = store.preview_document("vector.svg")
    decoded_svg = base64.b64decode(svg_preview["data_url"].split(",", 1)[1])
    assert svg_preview["kind"] == "image"
    assert decoded_svg.startswith(b"\x89PNG\r\n\x1a\n")
    assert svg_preview["format"] == "svg"
    assert svg_preview["width"] > 0
    assert svg_preview["height"] > 0
    assert svg_preview["bytes"] == len(raw_svg)
    assert svg_preview["truncated"] is False
    assert "<svg" in svg_preview["content"]

    assert store.read_file_preview("source.py") == {
        "path": "source.py",
        "content": "print('ok')\n",
        "truncated": False,
    }

    (repo / ".gitignore").write_text("ignored/\n", encoding="utf-8")
    (repo / "ignored").mkdir()
    write_png(repo / "ignored" / "image.png")
    (tmp_path / "outside.png").write_bytes(raw_png)
    with pytest.raises(ValueError):
        store.read_file_preview("../outside.png")
    with pytest.raises(ValueError):
        store.read_file_preview(r"C:\outside.png")
    with pytest.raises(ValueError):
        store.read_file_preview("ignored/image.png")

    (repo / "corrupt.png").write_bytes(b"not a png")
    with pytest.raises(ValueError):
        store.read_file_preview("corrupt.png")

    monkeypatch.setattr(store_module, "CODE_MAX_IMAGE_BYTES", len(raw_png) - 1)
    with pytest.raises(ValueError, match="25 MB"):
        store.read_file_preview("image.png")


def test_coding_skill_docs_list_expanded_tools():
    root = Path(__file__).parents[1] / "src" / "fireflyccw" / "coding" / "skills"
    skill = (root / "SKILL.md").read_text(encoding="utf-8")
    implement = (root / "references" / "implement.md").read_text(encoding="utf-8")
    debug = (root / "references" / "debug.md").read_text(encoding="utf-8")
    tools = (
        "repo_overview", "code_search", "code_outline", "find_symbols", "code_diagnostics",
        "git_show", "git_blame", "move_file", "copy_file", "web_search", "fetch_web_page",
        "download_web_file", "search_web_images", "fetch_web_image", "show_workspace_image",
        "start_background_command", "check_background_command", "stop_background_command",
        "list_background_commands",
    )
    assert all(tool in skill for tool in tools)
    assert all(tool in implement for tool in (
        "code_outline", "find_symbols", "code_diagnostics", "move_file", "copy_file",
        "download_web_file", "show_workspace_image", "start_background_command",
        "check_background_command", "stop_background_command", "list_background_commands",
    ))
    assert all(tool in debug for tool in (
        "code_diagnostics", "code_outline", "find_symbols", "git_blame", "git_show",
        "check_background_command", "list_background_commands", "stop_background_command",
        "web_search", "fetch_web_page", "download_web_file", "show_workspace_image",
    ))
