"""Safe inspection and cleanup helpers for local paper and figure caches."""

from __future__ import annotations

import configparser
import json
import os
import re
import sqlite3
import stat
import threading
from datetime import datetime, timezone
from pathlib import Path
from .i18n import tr


DEFAULT_AUTO_CLEAN = True
DEFAULT_PAPER_CACHE_LIMIT_MB = 500
ALLOWED_CACHE_LIMITS_MB = (200, 500, 1024, 2048)
FIGURE_NAME_RE = re.compile(r"^[0-9a-f]{32}\.png$")
FIGURE_REF_RE = re.compile(r"firefly-figure://([0-9a-f]{32}\.png)")
_PAPER_NAME_RE = re.compile(r"^([0-9a-f]{64})\.(json|pdf)$")
_PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CACHE_LOCK = threading.Lock()
_REFERENCED_CACHE: dict[str, tuple[tuple, frozenset[str]]] = {}
_STATS_CACHE: dict[str, tuple[tuple, dict]] = {}
_CACHE_LIMIT = 64


def _path_signature(path: Path) -> tuple:
    try:
        info = path.stat()
    except OSError:
        return (False, 0, 0)
    return (True, info.st_mtime_ns, info.st_size)


def _database_signature(root: Path) -> tuple:
    return tuple(
        _path_signature(root / name)
        for name in ("conversations.sqlite", "conversations.sqlite-wal")
    )


def _directory_signature(directory: Path, suffixes: set[str] | None = None) -> tuple:
    if not _safe_directory(directory):
        return (False,)
    result = [_path_signature(directory)]
    try:
        entries = sorted(directory.iterdir(), key=lambda item: item.name)
    except OSError:
        entries = []
    for path in entries:
        if _is_link(path) or not path.is_file():
            continue
        if suffixes is not None and path.suffix.lower() not in suffixes:
            continue
        result.append((path.name, *_path_signature(path)))
    return tuple(result)


def _stats_signature(root: Path) -> tuple:
    cache_signature = []
    for cache_dir in _iter_cache_dirs(root):
        cache_signature.append((str(cache_dir), _directory_signature(cache_dir, {".json", ".pdf"})))
    return (
        _database_signature(root),
        _directory_signature(root / "figures", {".png"}),
        tuple(cache_signature),
    )


def _invalidate_root(root: Path):
    key = str(Path(root).resolve())
    with _CACHE_LOCK:
        _REFERENCED_CACHE.pop(key, None)
        _STATS_CACHE.pop(key, None)


def _is_link(path: Path) -> bool:
    try:
        info = path.lstat()
        return stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        )
    except OSError:
        return True


def _safe_directory(path: Path) -> bool:
    # Check every ancestor before traversing; resolve() alone hides junctions.
    path = Path(os.path.abspath(path))
    for part in reversed((path, *path.parents)):
        if _is_link(part) or not part.is_dir():
            return False
    return True


def _iter_cache_dirs(root: Path):
    root = Path(root)
    if not _safe_directory(root):
        return
    direct = root / "paper-cache"
    if not _is_link(direct) and direct.is_dir():
        yield direct
    writing = root / "writing"
    if not _is_link(writing) and writing.is_dir():
        try:
            children = tuple(writing.iterdir())
        except OSError:
            children = ()
        for child in children:
            if _is_link(child):
                continue
            cache_dir = child / "paper-cache"
            if not _is_link(cache_dir) and cache_dir.is_dir():
                yield cache_dir


def _iter_regular_files(directory: Path, suffixes: set[str] | None = None):
    if not _safe_directory(directory):
        return
    try:
        entries = tuple(directory.iterdir())
    except OSError:
        return
    for path in entries:
        if _is_link(path) or not path.is_file():
            continue
        if suffixes is not None and path.suffix.lower() not in suffixes:
            continue
        yield path


def read_cache_policy(root: Path) -> tuple[bool, int]:
    auto_clean = DEFAULT_AUTO_CLEAN
    limit_mb = DEFAULT_PAPER_CACHE_LIMIT_MB
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(Path(root) / "preferences.ini", encoding="utf-8")
        section = next((name for name in parser.sections() if name.lower() == "general"), None)
        if section is None:
            return auto_clean, limit_mb
        raw_enabled = parser.get(section, "auto_clean_cache", fallback=None)
        if raw_enabled is not None:
            value = raw_enabled.strip().lower()
            if value in {"true", "false"}:
                auto_clean = value == "true"
        raw_limit = parser.get(section, "paper_cache_limit_mb", fallback=None)
        if raw_limit is not None:
            try:
                parsed = int(raw_limit.strip())
            except (TypeError, ValueError):
                parsed = None
            if parsed in ALLOWED_CACHE_LIMITS_MB:
                limit_mb = parsed
    except (OSError, UnicodeError, configparser.Error):
        pass
    return auto_clean, limit_mb


def referenced_figures(root: Path) -> set[str]:
    root = Path(root)
    database = root / "conversations.sqlite"
    if not _safe_directory(database.parent):
        raise OSError(tr("配图引用数据库路径不可安全读取。"))
    if not database.exists() and not database.is_symlink():
        return set()
    if _is_link(database):
        raise OSError(tr("配图引用数据库路径不可安全读取。"))
    cache_key = str(root.resolve())
    signature = _database_signature(root)
    with _CACHE_LOCK:
        cached = _REFERENCED_CACHE.get(cache_key)
    if cached is not None and cached[0] == signature:
        return set(cached[1])
    connection = None
    try:
        connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
        rows = connection.execute(
            "SELECT content FROM messages WHERE content LIKE '%firefly-figure://%'"
        )
        result = {
            match
            for (content,) in rows
            for match in FIGURE_REF_RE.findall(content if isinstance(content, str) else "")
        }
        signature = _database_signature(root)
        with _CACHE_LOCK:
            _REFERENCED_CACHE[cache_key] = (signature, frozenset(result))
            while len(_REFERENCED_CACHE) > _CACHE_LIMIT:
                _REFERENCED_CACHE.pop(next(iter(_REFERENCED_CACHE)))
        return result
    except sqlite3.Error as error:
        if "no such table" in str(error).lower():
            signature = _database_signature(root)
            with _CACHE_LOCK:
                _REFERENCED_CACHE[cache_key] = (signature, frozenset())
                while len(_REFERENCED_CACHE) > _CACHE_LIMIT:
                    _REFERENCED_CACHE.pop(next(iter(_REFERENCED_CACHE)))
            return set()
        raise OSError(tr("无法读取会话配图引用，未清理配图。")) from error
    finally:
        if connection is not None:
            connection.close()

def _paper_files(cache_dir: Path):
    for path in _iter_regular_files(cache_dir, {".json", ".pdf"}):
        match = _PAPER_NAME_RE.fullmatch(path.name)
        if match:
            yield path, match.group(1)


def storage_stats(root: Path) -> dict:
    root = Path(root)
    cache_key = str(root.resolve())
    signature = _stats_signature(root)
    with _CACHE_LOCK:
        cached = _STATS_CACHE.get(cache_key)
    if cached is not None and cached[0] == signature:
        return dict(cached[1])
    paper_digests = set()
    paper_files = 0
    paper_bytes = 0
    for cache_dir in _iter_cache_dirs(Path(root)):
        for path, digest in _paper_files(cache_dir):
            try:
                size = path.stat().st_size
            except OSError:
                continue
            paper_digests.add(digest)
            paper_files += 1
            paper_bytes += size

    figure_count = 0
    figure_bytes = 0
    orphan_figure_count = 0
    orphan_figure_bytes = 0
    try:
        referenced = referenced_figures(Path(root))
    except OSError:
        referenced = None
    figures_dir = Path(root) / "figures"
    for path in _iter_regular_files(figures_dir, {".png"}):
        if not FIGURE_NAME_RE.fullmatch(path.name):
            continue
        try:
            size = path.stat().st_size
        except OSError:
            continue
        figure_count += 1
        figure_bytes += size
        if referenced is not None and path.name not in referenced:
            orphan_figure_count += 1
            orphan_figure_bytes += size
    result = {
        "paper_count": len(paper_digests),
        "paper_files": paper_files,
        "paper_bytes": paper_bytes,
        "figure_count": figure_count,
        "figure_bytes": figure_bytes,
        "orphan_figure_count": orphan_figure_count,
        "orphan_figure_bytes": orphan_figure_bytes,
    }
    with _CACHE_LOCK:
        _STATS_CACHE[cache_key] = (signature, dict(result))
        while len(_STATS_CACHE) > _CACHE_LIMIT:
            _STATS_CACHE.pop(next(iter(_STATS_CACHE)))
    return result


def _paper_groups(root: Path):
    groups = []
    for cache_dir in _iter_cache_dirs(Path(root)):
        grouped = {}
        for path, digest in _paper_files(cache_dir):
            grouped.setdefault(digest, []).append(path)
        for digest, files in grouped.items():
            try:
                last_used = max(path.stat().st_mtime for path in files)
                total = sum(path.stat().st_size for path in files)
            except OSError:
                continue
            groups.append((cache_dir, digest, files, last_used, total))
    return groups


def _valid_project_id(project_id: str) -> bool:
    return project_id == "" or (
        isinstance(project_id, str) and _PROJECT_ID_RE.fullmatch(project_id) is not None
    )


def _valid_digest(digest: str) -> bool:
    return isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) is not None


def _project_names(root: Path) -> dict[str, str]:
    database = Path(root) / "conversations.sqlite"
    if not _safe_directory(database.parent) or _is_link(database) or not database.is_file():
        return {}
    connection = None
    try:
        connection = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
        return {
            project_id: name
            for project_id, name in connection.execute("SELECT id, name FROM projects")
            if isinstance(project_id, str) and isinstance(name, str) and name
        }
    except (OSError, sqlite3.Error):
        return {}
    finally:
        if connection is not None:
            connection.close()


def list_paper_cache(root: Path) -> list[dict]:
    root = Path(root)
    names = _project_names(root)
    items = []
    for cache_dir, digest, _, last_used, total in sorted(
        _paper_groups(root), key=lambda item: item[3], reverse=True
    ):
        project_id = ""
        relative = cache_dir.relative_to(root).parts
        if len(relative) == 3 and relative[0] == "writing" and relative[2] == "paper-cache":
            project_id = relative[1]
        if not _valid_project_id(project_id) or not _safe_directory(cache_dir):
            continue
        metadata = {}
        metadata_path = cache_dir / f"{digest}.json"
        pdf_path = cache_dir / f"{digest}.pdf"
        has_json = not _is_link(metadata_path) and metadata_path.is_file()
        has_pdf = not _is_link(pdf_path) and pdf_path.is_file()
        if not has_json and not has_pdf:
            continue
        if has_json:
            try:
                raw = json.loads(metadata_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    metadata = raw
            except (OSError, UnicodeError, ValueError, TypeError):
                pass
        canonical_id = metadata.get("canonical_id")
        if not isinstance(canonical_id, str) or not canonical_id:
            canonical_id = digest[:12]
        text = {
            key: metadata.get(key) if isinstance(metadata.get(key), str) else ""
            for key in ("source_label", "source_url", "format", "fetched_at")
        }
        pages = metadata.get("pages")
        items.append({
            "project_id": project_id,
            "project_name": names.get(project_id, project_id or tr("全局缓存")),
            "digest": digest,
            "canonical_id": canonical_id,
            **text,
            "page_count": len(pages) if isinstance(pages, list) else 0,
            "has_pdf": has_pdf,
            "has_json": has_json,
            "bytes": total,
            "size_text": format_bytes(total),
            "updated_at": datetime.fromtimestamp(last_used, timezone.utc).isoformat(),
        })
    return items


def delete_paper_cache_item(root: Path, project_id: str, digest: str) -> dict:
    if not _valid_project_id(project_id) or not _valid_digest(digest):
        raise ValueError(tr("缓存项目或摘要标识无效。"))
    root = Path(root)
    cache_dir = root / "paper-cache" if project_id == "" else root / "writing" / project_id / "paper-cache"
    deleted_files = freed_bytes = 0
    for extension in ("json", "pdf"):
        size = _unlink_cache_file(root, cache_dir / f"{digest}.{extension}")
        if size is not None:
            deleted_files += 1
            freed_bytes += size
    result = {"deleted_files": deleted_files, "freed_bytes": freed_bytes}
    _invalidate_root(root)
    return result


def resolve_paper_cache_target(root: Path, project_id: str, digest: str) -> Path | None:
    if not _valid_project_id(project_id) or not _valid_digest(digest):
        return None
    root = Path(os.path.abspath(root))
    cache_dir = root / "paper-cache" if project_id == "" else root / "writing" / project_id / "paper-cache"
    if not _safe_directory(cache_dir):
        return None
    pdf = cache_dir / f"{digest}.pdf"
    if not _is_link(pdf) and pdf.is_file():
        return pdf
    metadata = cache_dir / f"{digest}.json"
    if not _is_link(metadata) and metadata.is_file():
        return cache_dir
    return None


def list_figures(root: Path) -> list[dict]:
    root = Path(root)
    try:
        referenced = referenced_figures(root)
    except OSError:
        referenced = None
    items = []
    for path in _iter_regular_files(root / "figures", {".png"}):
        if FIGURE_NAME_RE.fullmatch(path.name) is None:
            continue
        try:
            info = path.stat()
        except OSError:
            continue
        items.append({
            "figure_id": path.name,
            "bytes": info.st_size,
            "size_text": format_bytes(info.st_size),
            "referenced": None if referenced is None else path.name in referenced,
            "updated_at": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(),
        })
    return sorted(items, key=lambda item: item["updated_at"], reverse=True)


def delete_figure_item(root: Path, figure_id: str) -> dict:
    if not isinstance(figure_id, str) or FIGURE_NAME_RE.fullmatch(figure_id) is None:
        raise ValueError(tr("配图标识无效。"))
    size = _unlink_cache_file(Path(root), Path(root) / "figures" / figure_id)
    result = {
        "deleted_files": int(size is not None),
        "freed_bytes": size or 0,
    }
    _invalidate_root(root)
    return result


def prune_paper_cache(
    root: Path,
    *,
    limit_bytes: int | None = None,
    enabled: bool | None = None,
) -> dict:
    if enabled is None or limit_bytes is None:
        policy_enabled, policy_limit_mb = read_cache_policy(Path(root))
        if enabled is None:
            enabled = policy_enabled
        if limit_bytes is None:
            limit_bytes = policy_limit_mb * 1024 * 1024
    if not enabled:
        result = {"deleted_papers": 0, "deleted_files": 0, "freed_bytes": 0}
        _invalidate_root(root)
        return result

    groups = sorted(_paper_groups(Path(root)), key=lambda item: item[3])
    total_bytes = sum(group[4] for group in groups)
    deleted_papers = deleted_files = freed_bytes = 0
    for _, _, files, _, _ in groups:
        if total_bytes <= limit_bytes:
            break
        removed = 0
        group_freed = 0
        for path in files:
            size = _unlink_cache_file(Path(root), path)
            if size is None:
                continue
            deleted_files += 1
            removed += 1
            group_freed += size
        if removed:
            deleted_papers += 1
            freed_bytes += group_freed
        total_bytes -= group_freed
    result = {
        "deleted_papers": deleted_papers,
        "deleted_files": deleted_files,
        "freed_bytes": freed_bytes,
    }
    _invalidate_root(root)
    return result


def _unlink_cache_file(root: Path, path: Path) -> int | None:
    root = Path(os.path.abspath(root))
    path = Path(os.path.abspath(path))
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return None
    allowed = (
        len(parts) == 2 and parts[0] == "paper-cache"
        or len(parts) == 4 and parts[0] == "writing" and parts[2] == "paper-cache"
    ) and (_PAPER_NAME_RE.fullmatch(path.name) or path.suffix.lower() == ".tmp")
    allowed = allowed or (
        len(parts) == 2 and parts[0] == "figures" and FIGURE_NAME_RE.fullmatch(path.name)
    )
    if not allowed or not _safe_directory(path.parent) or _is_link(path):
        return None
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode):
            return None
        path.unlink()
        return info.st_size
    except OSError:
        return None


def clear_paper_cache(root: Path) -> dict:
    deleted_digests = set()
    deleted_files = freed_bytes = 0
    for cache_dir in _iter_cache_dirs(Path(root)):
        for path in _iter_regular_files(cache_dir, {".json", ".pdf", ".tmp"}):
            size = _unlink_cache_file(Path(root), path)
            if size is None:
                continue
            match = _PAPER_NAME_RE.fullmatch(path.name)
            if match:
                deleted_digests.add(match.group(1))
            deleted_files += 1
            freed_bytes += size
    result = {
        "deleted_papers": len(deleted_digests),
        "deleted_files": deleted_files,
        "freed_bytes": freed_bytes,
    }
    _invalidate_root(root)
    return result


def clean_figures(root: Path, *, unreferenced_only: bool = True) -> dict:
    keep = referenced_figures(Path(root)) if unreferenced_only else set()
    deleted_files = freed_bytes = 0
    figures_dir = Path(root) / "figures"
    for path in _iter_regular_files(figures_dir, {".png"}):
        if not FIGURE_NAME_RE.fullmatch(path.name) or path.name in keep:
            continue
        size = _unlink_cache_file(Path(root), path)
        if size is None:
            continue
        deleted_files += 1
        freed_bytes += size
    result = {"deleted_files": deleted_files, "freed_bytes": freed_bytes}
    _invalidate_root(root)
    return result


def format_bytes(size: int) -> str:
    size = max(0, int(size))
    if size < 1024:
        return f"{size} B"
    value = float(size)
    for unit in ("KB", "MB"):
        value /= 1024
        if value < 1024:
            return f"{value:.1f} {unit}"
    return f"{value / 1024:.2f} GB"
