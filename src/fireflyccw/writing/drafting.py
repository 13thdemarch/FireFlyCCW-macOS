"""Create and extend manuscripts as real project files, not chat-only drafts."""

import json
import tempfile
from pathlib import Path
from typing import Literal

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field

from fireflyccw.review.documents import MAX_TEXT, decode, office, parse
from .tools import _LOCK, _atomic_save, _path, _version
from ..i18n import tr


# i18n: not-user-visible — prompt/tool-layer text.
class DraftBlock(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["title", "heading", "paragraph"]
    text: str = Field(min_length=1, max_length=20000, description="一段真实撰写的正文或标题，不含换行")
    level: int = Field(default=1, ge=1, le=3, description="heading 的级别；title/paragraph 忽略此字段")


# i18n: not-user-visible — prompt/tool-layer text.
def _draft(root, file_path, blocks, mode, version):
    create = mode == "create"
    path = _path(root, file_path, create=create)
    suffix = path.suffix.lower()
    if suffix not in {".docx", ".md", ".markdown", ".txt"}:
        raise ValueError(tr("撰写工具支持 DOCX、Markdown、TXT；LaTeX 请用文本写入工具保留原生命令。"))
    if not 1 <= len(blocks) <= 100:
        raise ValueError(tr("每批请提交 1–100 个标题/正文段落；长文按章节续写。"))
    if sum(len(block.text) for block in blocks) > MAX_TEXT:
        raise ValueError(tr("本批文字超过 200000 字符，请按章节提交。"))
    for block in blocks:
        if not block.text.strip() or any(ord(c) < 32 for c in block.text):
            raise ValueError(tr("每个 block 必须是一个非空段落，不含换行或控制字符；多个段落用多个 block。"))
    before = None if create else path.read_bytes()
    if create and version:
        raise ValueError(tr("新建不接受 version；已有文件请使用 append 并提供读取到的版本。"))
    if not create and (not version or _version(before) != version):
        raise ValueError(tr("续写的版本已过期或缺失，未保存；请先 inspect_document。"))
    if suffix == ".docx":
        old_units = [] if create else parse(before, suffix, allow_empty=True)["units"]
        with tempfile.TemporaryDirectory(prefix="firefly-draft-") as folder:
            working = Path(folder) / "draft.docx"
            if create:
                office("create", working)
            else:
                working.write_bytes(before)
            commands = []
            for block in blocks:
                style = {"title": "Title", "heading": f"Heading{block.level}", "paragraph": "Normal"}[block.kind]
                commands.append({"command": "add", "parent": "/body", "type": "paragraph",
                                 "props": {"text": block.text, "style": style}})
            batch = Path(folder) / "blocks.json"
            batch.write_text(json.dumps(commands, ensure_ascii=False), encoding="utf-8")
            office("batch", working, "--input", batch, "--stop-on-error")
            office("close", working)
            output = working.read_bytes()
            updated = parse(output, suffix)
            expected = [u["text"] for u in old_units] + [b.text for b in blocks]
            if [u["text"] for u in updated["units"]] != expected:
                raise ValueError(tr("生成文档的正文或顺序与提交内容不符，未保存。"))
            if office("validate", working)["data"]["count"]:
                raise ValueError(tr("生成的 Word 未通过 OpenXML 结构校验，未保存。"))
            new_units = updated["units"][len(old_units):]
            for unit, command in zip(new_units, commands):
                if unit.get("format", {}).get("styleId", "Normal") != command["props"]["style"]:
                    raise ValueError(tr("生成文档的标题/正文样式与请求不符，未保存。"))
    else:
        old_text, encoding = ("", "utf-8") if create else decode(before)
        newline = "\r\n" if "\r\n" in old_text else "\n"
        parts = []
        for block in blocks:
            prefix = ""
            if suffix in {".md", ".markdown"}:
                if block.kind == "title":
                    prefix = "# "
                elif block.kind == "heading":
                    prefix = "#" * block.level + " "
            parts.append(prefix + block.text)
        separator = ""
        if old_text:
            separator = "" if old_text.endswith(newline * 2) else (newline if old_text.endswith(newline) else newline * 2)
        text = old_text + separator + (newline * 2).join(parts) + newline
        output = text.encode(encoding)
        parse(output, suffix)
    path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_save(path, before, output)
    return {
        "saved": True, "path": "/" + path.relative_to(root).as_posix(),
        "version": _version(output), "mode": mode, "added_blocks": len(blocks),
        "headings": [b.text for b in blocks if b.kind != "paragraph"],
        "note": "已写入项目文件，新增/续写可在审视查看。结构校验不等于事实核验或 Word 分页验收。",
    }


# i18n: not-user-visible — prompt/tool-layer text.
def drafting_tool(files_root):
    root = Path(files_root).resolve()

    @tool
    def draft_document(
        file_path: str, blocks: list[DraftBlock],
        mode: Literal["create", "append"] = "create", version: str = "",
    ) -> dict:
        """从已撰写的标题/正文创建真实文档，或按章节向草稿末尾续写。

        支持 /documents/draft.docx、.md、.markdown、.txt。无须已有原文。
        blocks 顺序即文档顺序，每项是 title/heading/paragraph；每项 text 仅一段。
        create 拒绝覆盖同名文件，version 留空；append 必须传 inspect_document
        的当前 version，在末尾添加章节，不替换已写内容。重试追加前重新读取，
        避免重复章节；改已有句子用 revise_document。长稿分批，每批1–100段。
        正文由模型根据用户要求与已提供材料撰写，缺失数据/引用要明确待补，
        不得虚构研究结果。本工具只核验落盘结构，不替代事实与论证检查。
        """
        try:
            with _LOCK:
                return _draft(root, file_path, blocks, mode, version)
        except (ValueError, OSError) as error:
            return {"saved": False, "error": str(error)}

    return draft_document
