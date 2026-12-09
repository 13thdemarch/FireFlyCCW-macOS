"""Application preferences, separate from model-provider credentials."""

import json
import os
import re

from PySide6.QtCore import QObject, QSettings, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from fireflyccw.autostart import (
    get_autostart_enabled,
    is_autostart_supported,
    set_autostart_enabled,
)
from fireflyccw.character.firefly.voice_core import (
    CHAT_EXPRESSION_FREQUENCIES,
    DEFAULT_CHAT_EXPRESSION_FREQUENCY,
    normalize_chat_expression_frequency,
)
from fireflyccw.storage_cache import (
    ALLOWED_CACHE_LIMITS_MB,
    _is_link,
    _iter_cache_dirs,
    _safe_directory,
    clean_figures,
    clear_paper_cache,
    delete_figure_item,
    delete_paper_cache_item,
    format_bytes,
    list_figures,
    list_paper_cache,
    prune_paper_cache,
    resolve_paper_cache_target,
    storage_stats,
)
from fireflyccw import i18n, updater
from .i18n import tr


DEFAULT_FONT_SIZE = 15
MIN_FONT_SIZE = 12
MAX_FONT_SIZE = 22
DEFAULT_SCREEN_INTERVAL = 90
MIN_SCREEN_INTERVAL = 20
MAX_SCREEN_INTERVAL = 1800
SCREEN_COMPANION_MODES = {"smart", "interval", "manual"}
SCREEN_COMPANION_STYLES = {"canon", "lively", "quiet", "warm"}
SCREEN_COMPANION_MEMORY_MODES = {"off", "replies_only", "replies_and_habits"}
DEFAULT_SCREEN_MEMORY_MODE = "replies_and_habits"
DEFAULT_SCREEN_STYLE = "canon"
DEFAULT_BUBBLE_DURATION = 11
MIN_BUBBLE_DURATION = 4
MAX_BUBBLE_DURATION = 60
DEFAULT_RANDOM_INTERVAL_MIN = 120
DEFAULT_RANDOM_INTERVAL_MAX = 600
CODE_DEFAULT_MODES = {"implement", "plan", "debug", "review"}
CODE_SETTING_DEFAULTS = {
    "code_default_mode": "implement",
    "code_permission_mode": "request_review",
    "code_default_web_search": False,
    "code_protect_sensitive_files": True,
    "code_subagents_enabled": True,
    "code_rubric_enabled": False,
    "code_load_agents_md": False,
    "code_discover_workspace_skills": True,
}
COLOR_PRESETS = {
    "firefly": {"dark": {"accent": "#5ce5c2", "code": "#f0b27a"}, "light": {"accent": "#148468", "code": "#b84a27"}},
    "ocean": {"dark": {"accent": "#72c7ff", "code": "#8bd5ff"}, "light": {"accent": "#1769aa", "code": "#1667a8"}},
    "violet": {"dark": {"accent": "#b8a2ff", "code": "#d2b8ff"}, "light": {"accent": "#7450b5", "code": "#7048aa"}},
    "rose": {"dark": {"accent": "#ff9fbe", "code": "#ffb0c6"}, "light": {"accent": "#c34b72", "code": "#b63f68"}},
    "amber": {"dark": {"accent": "#f4c56d", "code": "#f3b36d"}, "light": {"accent": "#a96e12", "code": "#a45d1b"}},
    "emerald": {"dark": {"accent": "#69e1a8", "code": "#82dcb0"}, "light": {"accent": "#168458", "code": "#18794e"}},
}
COLOR_PRESET_NAMES = set(COLOR_PRESETS) | {"custom"}
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_UI_LANGUAGE = i18n.DEFAULT_LANGUAGE
UI_LANGUAGES = set(i18n.SUPPORTED)


def _parse_ui_language(value):
    return value if isinstance(value, str) and value in UI_LANGUAGES else DEFAULT_UI_LANGUAGE


def _parse_font_size(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        size = value
    elif isinstance(value, str) and value.strip().isdigit():
        size = int(value.strip())
    else:
        return None
    return size if MIN_FONT_SIZE <= size <= MAX_FONT_SIZE else None


def _parse_bool(value, default=True):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        value = value.strip().lower()
        if value in {"true", "false"}:
            return value == "true"
    return default


def _parse_color(value):
    if value == "":
        return ""
    if not isinstance(value, str) or not COLOR_RE.fullmatch(value):
        return None
    return value.lower()


def _parse_color_preset(value):
    return value if isinstance(value, str) and value in COLOR_PRESET_NAMES else None


def _active_palette(prefs):
    theme = prefs.get("theme", "dark")
    preset = prefs.get("color_preset", "firefly")
    base = COLOR_PRESETS.get(preset, COLOR_PRESETS["firefly"])[theme]
    return {"accent": prefs.get("custom_accent") or base["accent"], "code": prefs.get("custom_code") or base["code"], "bg": prefs.get("custom_bg", "")}


def _parse_cache_limit(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    return value if value in ALLOWED_CACHE_LIMITS_MB else None


def _parse_screen_interval(value):
    if isinstance(value, bool):
        return None
    try:
        sec = int(value)
    except (TypeError, ValueError):
        return None
    return sec if MIN_SCREEN_INTERVAL <= sec <= MAX_SCREEN_INTERVAL else None


def _parse_strict_int(value, minimum, maximum):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if minimum <= value <= maximum else None


def _parse_persisted_int(value, minimum, maximum):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and value.strip().isdigit():
        number = int(value.strip())
    else:
        return None
    return number if minimum <= number <= maximum else None


def _parse_code_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().lower() in {"true", "false"}:
        return value.strip().lower() == "true"
    return None


class _UpdateWorker(QThread):
    progressed = Signal(str)
    completed = Signal(str)

    def __init__(self, *, operation, data_root, feed_url=None, manifest=None, parent=None):
        super().__init__(parent)
        self.operation = operation
        self.data_root = data_root
        self.feed_url = feed_url
        self.manifest = manifest

    def _progress(self, stage, percent, message):
        self.progressed.emit(json.dumps({
            "stage": stage,
            "progress_percent": percent,
            "message": message,
        }, ensure_ascii=False))

    def run(self):
        try:
            if self.operation == "check":
                result = updater.check_for_updates(feed_url=self.feed_url)
            else:
                result = updater.apply_hot_update(
                    self.manifest,
                    data_root=self.data_root,
                    progress=self._progress,
                )
            result["operation"] = self.operation
            self.completed.emit(json.dumps(result, ensure_ascii=False))
        except Exception as error:
            self.completed.emit(json.dumps({
                "ok": False,
                "operation": self.operation,
                "message": str(error)[:500] or tr("更新操作失败。"),
            }, ensure_ascii=False))


class PreferencesBridge(QObject):
    changed = Signal(str)
    themeChanged = Signal(str)
    paletteChanged = Signal(str)
    languageChanged = Signal(str)
    screenCompanionChanged = Signal(str)
    updateProgress = Signal(str)
    updateCompleted = Signal(str)

    def __init__(self, parent, *, root, desktop=None):
        super().__init__(parent)
        self.root = root
        self.desktop = desktop
        self.settings = QSettings(str(root / "preferences.ini"), QSettings.Format.IniFormat)
        self._update_worker = None
        self._update_manifest = None
        self._update_installing = False

    def current(self):
        start_mode = self.settings.value("start_mode", "chat")
        if not isinstance(start_mode, str) or start_mode not in {"chat", "writing", "code"}:
            start_mode = "chat"
        chat_expression_frequency = normalize_chat_expression_frequency(
            self.settings.value("chat_expression_frequency", DEFAULT_CHAT_EXPRESSION_FREQUENCY)
        )
        code_default_mode = self.settings.value("code_default_mode", CODE_SETTING_DEFAULTS["code_default_mode"])
        if code_default_mode not in CODE_DEFAULT_MODES:
            code_default_mode = CODE_SETTING_DEFAULTS["code_default_mode"]
        code_permission_mode = self.settings.value("code_permission_mode", CODE_SETTING_DEFAULTS["code_permission_mode"])
        if code_permission_mode not in {"request_review", "turbo"}:
            code_permission_mode = CODE_SETTING_DEFAULTS["code_permission_mode"]
        code_settings = {
            name: _parse_code_bool(self.settings.value(name, default))
            for name, default in CODE_SETTING_DEFAULTS.items()
            if isinstance(default, bool)
        }
        for name, default in CODE_SETTING_DEFAULTS.items():
            if isinstance(default, bool) and code_settings[name] is None:
                code_settings[name] = default
        theme = self.settings.value("theme", "dark")
        if theme not in {"dark", "light"}:
            theme = "dark"
        font_size = _parse_font_size(self.settings.value("font_size", DEFAULT_FONT_SIZE))
        if font_size is None:
            font_size = DEFAULT_FONT_SIZE
        ui_language = _parse_ui_language(self.settings.value("ui_language", DEFAULT_UI_LANGUAGE))
        auto_clean_cache = _parse_bool(self.settings.value("auto_clean_cache", True))
        paper_cache_limit_mb = _parse_cache_limit(self.settings.value("paper_cache_limit_mb", 500))
        if paper_cache_limit_mb is None:
            paper_cache_limit_mb = 500
        color_preset = _parse_color_preset(self.settings.value("color_preset", "firefly")) or "firefly"
        custom_accent = _parse_color(self.settings.value("custom_accent", ""))
        custom_code = _parse_color(self.settings.value("custom_code", ""))
        custom_bg = _parse_color(self.settings.value("custom_bg", ""))
        screen_enabled = _parse_bool(self.settings.value("screen_companion_enabled", False), default=False)
        screen_mode = self.settings.value("screen_companion_mode", "smart")
        if screen_mode not in SCREEN_COMPANION_MODES:
            screen_mode = "smart"
        screen_memory_mode = self.settings.value(
            "screen_companion_memory_mode", DEFAULT_SCREEN_MEMORY_MODE,
        )
        if not isinstance(screen_memory_mode, str) or screen_memory_mode not in SCREEN_COMPANION_MEMORY_MODES:
            screen_memory_mode = DEFAULT_SCREEN_MEMORY_MODE
        screen_interval = _parse_screen_interval(self.settings.value("screen_companion_interval", DEFAULT_SCREEN_INTERVAL))
        if screen_interval is None:
            screen_interval = DEFAULT_SCREEN_INTERVAL
        screen_style = self.settings.value("screen_companion_style", DEFAULT_SCREEN_STYLE)
        if not isinstance(screen_style, str) or screen_style not in SCREEN_COMPANION_STYLES:
            screen_style = DEFAULT_SCREEN_STYLE
        bubble_duration = _parse_persisted_int(
            self.settings.value("screen_companion_bubble_duration", DEFAULT_BUBBLE_DURATION),
            MIN_BUBBLE_DURATION, MAX_BUBBLE_DURATION,
        )
        if bubble_duration is None:
            bubble_duration = DEFAULT_BUBBLE_DURATION
        random_interval = _parse_bool(
            self.settings.value("screen_companion_random_interval", False), default=False,
        )
        interval_min = _parse_persisted_int(
            self.settings.value("screen_companion_interval_min", DEFAULT_RANDOM_INTERVAL_MIN),
            MIN_SCREEN_INTERVAL, MAX_SCREEN_INTERVAL,
        ) or DEFAULT_RANDOM_INTERVAL_MIN
        interval_max = _parse_persisted_int(
            self.settings.value("screen_companion_interval_max", DEFAULT_RANDOM_INTERVAL_MAX),
            MIN_SCREEN_INTERVAL, MAX_SCREEN_INTERVAL,
        ) or DEFAULT_RANDOM_INTERVAL_MAX
        if interval_min > interval_max:
            interval_max = interval_min
        screen_skip_fullscreen = _parse_bool(self.settings.value("screen_companion_skip_fullscreen", True), default=True)
        screen_ignore = str(self.settings.value("screen_companion_ignore", "") or "").strip()[:500]
        try:
            autostart_supported = is_autostart_supported()
            launch_at_startup = get_autostart_enabled()
        except OSError:
            autostart_supported = is_autostart_supported()
            launch_at_startup = False
        update_feed_url = str(
            self.settings.value("update_feed_url", "")
            or os.environ.get("FIREFLY_UPDATE_URL")
            or ""
        ).strip()
        return {
            "start_mode": start_mode,
            "chat_expression_frequency": chat_expression_frequency,
            "code_default_mode": code_default_mode,
            "code_permission_mode": code_permission_mode,
            **code_settings,
            "send_key": self.settings.value("send_key", "enter"),
            "theme": theme,
            "font_size": font_size,
            "ui_language": ui_language,
            "desktop_available": self.desktop is not None,
            "avatar_width": self.desktop.width() if self.desktop else 430,
            "avatar_on_top": self.desktop.always_on_top if self.desktop else True,
            "avatar_mirror_mode": getattr(self.desktop, "mirror_mode", "auto") if self.desktop else "auto",
            "screen_companion_enabled": screen_enabled,
            "screen_companion_mode": screen_mode,
            "screen_companion_memory_mode": screen_memory_mode,
            "screen_companion_interval": screen_interval,
            "screen_companion_style": screen_style,
            "screen_companion_bubble_duration": bubble_duration,
            "screen_companion_random_interval": random_interval,
            "screen_companion_interval_min": interval_min,
            "screen_companion_interval_max": interval_max,
            "screen_companion_skip_fullscreen": screen_skip_fullscreen,
            "screen_companion_ignore": screen_ignore,
            "data_path": str(self.root.resolve()),
            "auto_clean_cache": auto_clean_cache,
            "paper_cache_limit_mb": paper_cache_limit_mb,
            "color_preset": color_preset,
            "custom_accent": custom_accent or "",
            "custom_code": custom_code or "",
            "custom_bg": custom_bg or "",
            "autostart_supported": autostart_supported,
            "launch_at_startup": launch_at_startup,
            "app_version": updater.current_app_version(),
            "update_feed_url": update_feed_url,
            "skipped_update_version": str(self.settings.value("skipped_update_version", "") or "").strip(),
            "auto_update_check": not bool(os.environ.get("PYTEST_CURRENT_TEST")),
            "storage": storage_stats(self.root),
        }

    @Slot(result=str)
    def snapshot(self):
        return json.dumps(self.current(), ensure_ascii=False)

    @Slot(result=str)
    def i18nCatalog(self):
        language = _parse_ui_language(self.settings.value("ui_language", DEFAULT_UI_LANGUAGE))
        changed = language != i18n.current_language()
        i18n.set_language(language)
        if changed:
            self.languageChanged.emit(language)
        return json.dumps({"language": language, "catalog": i18n.catalog()}, ensure_ascii=False)

    @Slot(str, str, result=str)
    def setValue(self, name, value):
        if name == "font_size":
            parsed = _parse_font_size(value)
            if parsed is None:
                return self.result(False, tr("字体大小应在 {MIN_FONT_SIZE}–{MAX_FONT_SIZE} 像素之间。", MIN_FONT_SIZE=MIN_FONT_SIZE, MAX_FONT_SIZE=MAX_FONT_SIZE))
            stored = parsed
        elif name == "ui_language":
            if not isinstance(value, str) or value not in UI_LANGUAGES:
                return self.result(False, tr("界面语言无效。"))
            stored = value
        elif name == "paper_cache_limit_mb":
            parsed = _parse_cache_limit(value)
            if parsed is None:
                return self.result(False, tr("在线文献缓存上限无效。"))
            stored = parsed
        elif name == "color_preset":
            stored = _parse_color_preset(value)
            if stored is None:
                return self.result(False, tr("配色预设无效。"))
        elif name == "code_default_mode":
            if not isinstance(value, str) or value not in CODE_DEFAULT_MODES:
                return self.result(False, tr("编程默认模式无效。"))
            stored = value
        elif name == "code_permission_mode":
            if not isinstance(value, str) or value not in {"request_review", "turbo"}:
                return self.result(False, tr("设置值无效。"))
            stored = value
        elif name in {
            "code_default_web_search", "code_protect_sensitive_files",
            "code_subagents_enabled", "code_rubric_enabled",
            "code_load_agents_md", "code_discover_workspace_skills",
        }:
            stored = _parse_code_bool(value)
            if stored is None:
                return self.result(False, tr("设置值无效。"))
        else:
            allowed = {
                "start_mode": {"chat", "writing", "code"},
                "chat_expression_frequency": set(CHAT_EXPRESSION_FREQUENCIES),
                "send_key": {"enter", "ctrl_enter"},
                "theme": {"dark", "light"},
            }
            if (name not in allowed or not isinstance(value, str)
                    or value not in allowed[name]):
                return self.result(False, tr("设置值无效。"))
            stored = value
        old = self.settings.value(name)
        self.settings.setValue(name, stored)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            if old is None:
                self.settings.remove(name)
            else:
                self.settings.setValue(name, old)
            return self.result(False, tr("设置未能保存，请检查本地目录是否可写。"))
        if name == "ui_language":
            i18n.set_language(stored)
            self.languageChanged.emit(stored)
        if name == "theme":
            self.themeChanged.emit(stored)
        if name == "paper_cache_limit_mb" and _parse_bool(self.settings.value("auto_clean_cache", True)):
            try:
                prune_paper_cache(self.root)
            except Exception:
                pass
        current = self.current()
        snapshot = json.dumps(current, ensure_ascii=False)
        if name == "color_preset":
            self.paletteChanged.emit(json.dumps(_active_palette(current), ensure_ascii=False))
        self.changed.emit(snapshot)
        return self.result(
            True,
            tr("已保存。下次启动生效。") if name == "start_mode" else tr("已保存并生效。"),
            preferences=current,
        )

    @Slot(str, str, result=str)
    def save(self, name, value):
        return self.setValue(name, value)

    @Slot(str, result=str)
    def setCodeSettings(self, payload_json: str):
        try:
            payload = json.loads(payload_json)
        except (TypeError, ValueError):
            return self.result(False, tr("编程模式设置无效。"))
        if not isinstance(payload, dict):
            return self.result(False, tr("编程模式设置无效。"))
        current = self.current()
        updates = {}
        for name, default in CODE_SETTING_DEFAULTS.items():
            if name not in payload:
                updates[name] = current[name]
                continue
            value = payload[name]
            if name == "code_default_mode":
                if not isinstance(value, str) or value not in CODE_DEFAULT_MODES:
                    return self.result(False, tr("编程默认模式无效。"))
                updates[name] = value
            elif name == "code_permission_mode":
                if not isinstance(value, str) or value not in {"request_review", "turbo"}:
                    return self.result(False, tr("设置值无效。"))
                updates[name] = value
            else:
                parsed = _parse_code_bool(value)
                if parsed is None:
                    return self.result(False, tr("设置值无效。"))
                updates[name] = parsed
        old = {key: self.settings.value(key) for key in updates}
        for key, value in updates.items():
            self.settings.setValue(key, value)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            for key, value in old.items():
                if value is None:
                    self.settings.remove(key)
                else:
                    self.settings.setValue(key, value)
            self.settings.sync()
            return self.result(False, tr("设置未能保存，请检查本地目录是否可写。"))
        snap = self.current()
        self.changed.emit(json.dumps(snap, ensure_ascii=False))
        return self.result(True, tr("编程模式设置已保存并生效。"), preferences=snap)

    @Slot(str, result=str)
    def setThemeColors(self, payload_json: str):
        try:
            payload = json.loads(payload_json)
        except (TypeError, ValueError):
            return self.result(False, tr("配色数据无效。"))
        if not isinstance(payload, dict):
            return self.result(False, tr("配色数据无效。"))
        current = self.current()
        values = {key: payload.get(key, current[key]) for key in ("color_preset", "custom_accent", "custom_code", "custom_bg")}
        preset = _parse_color_preset(values["color_preset"])
        colors = {key: _parse_color(values[key]) for key in ("custom_accent", "custom_code", "custom_bg")}
        if preset is None or any(value is None for value in colors.values()):
            return self.result(False, tr("配色值无效。"))
        old = {key: self.settings.value(key) for key in values}
        for key, value in (("color_preset", preset), *colors.items()):
            self.settings.setValue(key, value)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            for key, value in old.items():
                if value is None:
                    self.settings.remove(key)
                else:
                    self.settings.setValue(key, value)
            return self.result(False, tr("设置未能保存，请检查本地目录是否可写。"))
        current = self.current()
        snapshot = json.dumps(current, ensure_ascii=False)
        self.paletteChanged.emit(json.dumps(_active_palette(current), ensure_ascii=False))
        self.changed.emit(snapshot)
        return self.result(True, tr("配色已保存并生效。"), preferences=current)

    @Slot(result=str)
    def resetThemeColors(self):
        result = json.loads(self.setThemeColors(json.dumps({
            "color_preset": "firefly",
            "custom_accent": "",
            "custom_code": "",
            "custom_bg": "",
        })))
        result["message"] = tr("已恢复默认配色。")
        return json.dumps(result, ensure_ascii=False)

    @Slot(bool, result=str)
    def setAutoCleanCache(self, enabled):
        old = self.settings.value("auto_clean_cache")
        self.settings.setValue("auto_clean_cache", bool(enabled))
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            if old is None:
                self.settings.remove("auto_clean_cache")
            else:
                self.settings.setValue("auto_clean_cache", old)
            return self.result(False, tr("设置未能保存，请检查本地目录是否可写。"))
        if enabled:
            try:
                prune_paper_cache(self.root)
                clean_figures(self.root, unreferenced_only=True)
            except Exception:
                pass
        self.changed.emit(self.snapshot())
        return self.result(True, tr("已保存并生效。"))

    @Slot(bool, result=str)
    def setLaunchAtStartup(self, enabled):
        ok, message = set_autostart_enabled(bool(enabled))
        if ok:
            self.changed.emit(self.snapshot())
        return self.result(ok, message)

    def _update_busy(self):
        return self._update_worker is not None and self._update_worker.isRunning()

    def is_update_in_progress(self):
        return self._update_busy()

    def _start_update(self, operation, *, manifest=None):
        if self._update_busy():
            return self.result(False, tr("更新操作正在进行中，请稍候。"))
        self._update_installing = operation == "apply"
        self._update_worker = _UpdateWorker(
            operation=operation,
            data_root=self.root,
            feed_url=self.current().get("update_feed_url") or None,
            manifest=manifest,
            parent=self,
        )
        self._update_worker.progressed.connect(
            self._emit_update_progress,
            Qt.ConnectionType.QueuedConnection,
        )
        self._update_worker.completed.connect(
            self._finish_update,
            Qt.ConnectionType.QueuedConnection,
        )
        self._update_worker.finished.connect(
            self._clear_update_worker,
            Qt.ConnectionType.QueuedConnection,
        )
        self._update_worker.start()
        return self.result(True, tr("正在检查更新。") if operation == "check" else tr("正在准备热更新。"))

    @Slot(result=str)
    def checkForUpdates(self):
        return self._start_update("check")

    @Slot(str, result=str)
    def applyHotUpdate(self, manifest_json=""):
        manifest = self._update_manifest
        if not isinstance(manifest, dict):
            return self.result(False, tr("请先点击检查更新后再执行热更新。"))
        return self._start_update("apply", manifest=manifest)

    @Slot(str, result=str)
    def setUpdateFeedUrl(self, value):
        value = str(value or "").strip()
        if value:
            try:
                value = updater.validate_update_url(value)
            except updater.UpdateError as error:
                return self.result(False, str(error))
        old = self.settings.value("update_feed_url")
        if value:
            self.settings.setValue("update_feed_url", value)
        else:
            self.settings.remove("update_feed_url")
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            if old is None:
                self.settings.remove("update_feed_url")
            else:
                self.settings.setValue("update_feed_url", old)
            return self.result(False, tr("更新源设置保存失败。"))
        self.changed.emit(self.snapshot())
        return self.result(True, tr("更新源已保存。") if value else tr("已恢复默认更新源。"))

    @Slot(str, result=str)
    def skipUpdateVersion(self, version):
        cleaned = str(version or "").strip().lstrip("vV")
        if cleaned:
            self.settings.setValue("skipped_update_version", cleaned)
        else:
            self.settings.remove("skipped_update_version")
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            return self.result(False, tr("保存忽略版本失败。"))
        self.changed.emit(self.snapshot())
        return self.result(True, tr("已忽略 v{cleaned} 更新提示。", cleaned=cleaned) if cleaned else tr("已恢复更新提示。"))

    @Slot(str, result=str)
    def openUpdateRelease(self, url):
        try:
            url = updater.validate_update_url(url)
        except updater.UpdateError as error:
            return self.result(False, str(error))
        opened = QDesktopServices.openUrl(QUrl(url))
        return self.result(opened, tr("已打开发布页。") if opened else tr("无法打开发布页。"))

    @Slot(result=str)
    def restartApplication(self):
        parent = self.parent()
        busy = bool(
            parent is not None
            and (
                getattr(getattr(parent, "bridge", None), "busy_id", None)
                or getattr(getattr(parent, "settings", None), "worker", None)
                or getattr(getattr(parent, "settings", None), "quota_worker", None)
            )
        )
        if self.is_update_in_progress() or busy:
            return self.result(False, tr("当前有更新或请求正在进行，请等待完成后再重启。"))
        if self.desktop is not None:
            QTimer.singleShot(0, self.desktop.restart)
        else:
            if parent is None:
                return self.result(False, tr("当前窗口无法重启。"))
            parent.restart_requested = True

            def close_parent():
                if not parent.close():
                    parent.restart_requested = False

            QTimer.singleShot(0, close_parent)
        return self.result(True, tr("正在重启 FireFlyCCW。"))

    @Slot(str)
    def _emit_update_progress(self, raw):
        self.updateProgress.emit(raw)

    @Slot(str)
    def _finish_update(self, raw):
        try:
            result = json.loads(raw)
        except (TypeError, ValueError):
            result = {"ok": False, "message": tr("更新操作返回数据无效。")}
        try:
            if result.get("operation") == "check" and result.get("ok"):
                self._update_manifest = result.get("manifest")
        finally:
            self._update_installing = False
        self.updateCompleted.emit(json.dumps(result, ensure_ascii=False))
        self.changed.emit(self.snapshot())

    @Slot()
    def _clear_update_worker(self):
        worker = self.sender()
        if worker is None:
            return
        if self._update_worker is worker:
            self._update_worker = None
        worker.deleteLater()

    def shutdown_updater(self):
        worker = self._update_worker
        if worker is None:
            self._update_installing = False
            return
        for signal, slot in (
            (worker.progressed, self._emit_update_progress),
            (worker.completed, self._finish_update),
            (worker.finished, self._clear_update_worker),
        ):
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        worker.requestInterruption()
        worker.quit()
        if worker.isRunning():
            worker.wait(5000)
        if self._update_worker is worker:
            self._update_worker = None
        worker.deleteLater()
        self._update_installing = False

    @Slot(result=str)
    def clearPaperCache(self):
        result = clear_paper_cache(self.root)
        self.changed.emit(self.snapshot())
        if not result["deleted_files"]:
            message = tr("当前没有在线文献缓存需要清理。")
        else:
            message = tr("已清理 {value1} 篇在线文献缓存，释放 {value2}。", value1=result['deleted_papers'], value2=format_bytes(result['freed_bytes']))
        return self.result(True, message)

    @Slot(bool, result=str)
    def clearFigures(self, unreferenced_only=True):
        try:
            result = clean_figures(self.root, unreferenced_only=bool(unreferenced_only))
        except OSError as error:
            return self.result(False, str(error))
        self.changed.emit(self.snapshot())
        if not result["deleted_files"]:
            message = tr("当前没有论文配图缓存需要清理。")
        elif unreferenced_only:
            message = tr("已清理 {value1} 张未引用配图，释放 {value2}。", value1=result['deleted_files'], value2=format_bytes(result['freed_bytes']))
        else:
            message = tr("已清空 {value1} 张论文配图缓存，释放 {value2}。", value1=result['deleted_files'], value2=format_bytes(result['freed_bytes']))
        return self.result(True, message)

    @Slot(result=str)
    def listPaperCache(self):
        return json.dumps({"ok": True, "items": list_paper_cache(self.root)}, ensure_ascii=False)

    @Slot(str, str, result=str)
    def openPaperCacheItem(self, project_id, digest):
        target = resolve_paper_cache_target(self.root, project_id, digest)
        if target is None:
            return self.result(False, tr("找不到对应的在线文献缓存。"))
        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))
        return self.result(opened, tr("已打开缓存文件。") if opened else tr("无法打开缓存文件。"))

    @Slot(str, str, result=str)
    def deletePaperCacheItem(self, project_id, digest):
        try:
            result = delete_paper_cache_item(self.root, project_id, digest)
        except ValueError as error:
            return self.result(False, str(error))
        self.changed.emit(self.snapshot())
        if result["deleted_files"]:
            message = tr("已删除 {value1} 个缓存文件，释放 {value2}。", value1=result['deleted_files'], value2=format_bytes(result['freed_bytes']))
        else:
            message = tr("对应的在线文献缓存不存在。")
        return self.result(True, message)

    @Slot(result=str)
    def openPaperCacheFolder(self):
        candidates = list(_iter_cache_dirs(self.root))
        writing = self.root / "writing"
        if len(candidates) == 1:
            target = candidates[0]
        else:
            if not writing.exists() and _safe_directory(self.root):
                try:
                    writing.mkdir()
                except OSError:
                    pass
            target = writing if _safe_directory(writing) else self.root
        if not _safe_directory(target):
            return self.result(False, tr("缓存目录不存在或路径不安全。"))
        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.absolute())))
        return self.result(opened, tr("已打开文献缓存目录。") if opened else tr("无法打开文献缓存目录。"))

    @Slot(result=str)
    def openFiguresFolder(self):
        target = self.root / "figures"
        if not _safe_directory(self.root):
            return self.result(False, tr("数据目录不存在或路径不安全。"))
        if target.exists() and _is_link(target):
            target = self.root
        elif not target.exists():
            try:
                target.mkdir()
            except OSError:
                target = self.root
        if not _safe_directory(target):
            target = self.root
        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.absolute())))
        return self.result(opened, tr("已打开论文配图目录。") if opened else tr("无法打开论文配图目录。"))

    @Slot(result=str)
    def listFigures(self):
        return json.dumps({"ok": True, "items": list_figures(self.root)}, ensure_ascii=False)

    @Slot(str, result=str)
    def deleteFigureItem(self, figure_id):
        try:
            result = delete_figure_item(self.root, figure_id)
        except ValueError as error:
            return self.result(False, str(error))
        self.changed.emit(self.snapshot())
        if result["deleted_files"]:
            message = tr("已删除配图缓存，释放 {value1}。", value1=format_bytes(result['freed_bytes']))
        else:
            message = tr("对应的配图缓存不存在。")
        return self.result(True, message)

    @Slot(int, result=str)
    def resizeAvatar(self, width):
        if self.desktop is None:
            return self.result(False, tr("桌面角色尚未启动。"))
        if not 240 <= width <= 900:
            return self.result(False, tr("角色宽度应在 240–900 像素之间。"))
        self.desktop.set_width(width)
        return self.desktop_result()

    @Slot(bool, result=str)
    def setAvatarOnTop(self, enabled):
        if self.desktop is None:
            return self.result(False, tr("桌面角色尚未启动。"))
        self.desktop.set_always_on_top(enabled)
        return self.desktop_result()

    @Slot(str, result=str)
    def setAvatarMirrorMode(self, mode):
        if self.desktop is None:
            return self.result(False, tr("桌面角色尚未启动。"))
        normalized = str(mode or "").strip()
        if normalized not in {"auto", "normal", "mirrored"}:
            return self.result(False, tr("角色朝向模式无效。"))
        self.desktop.set_mirror_mode(normalized)
        return self.desktop_result()

    @Slot(result=str)
    def resetAvatarPosition(self):
        if self.desktop is None:
            return self.result(False, tr("桌面角色尚未启动。"))
        self.desktop.reset_position()
        return self.desktop_result()

    @Slot(str, result=str)
    def setScreenCompanion(self, payload_json: str):
        try:
            payload = json.loads(payload_json)
        except (TypeError, ValueError):
            return self.result(False, tr("屏幕陪伴设置无效。"))
        if not isinstance(payload, dict):
            return self.result(False, tr("屏幕陪伴设置无效。"))
        current = self.current()
        enabled = _parse_bool(
            payload.get("enabled", current["screen_companion_enabled"]),
            default=current["screen_companion_enabled"],
        )
        mode = str(payload.get("mode", current["screen_companion_mode"]) or "smart").strip()
        if mode not in SCREEN_COMPANION_MODES:
            return self.result(False, tr("互动触发方式无效。"))
        memory_mode = payload.get("memory_mode", current["screen_companion_memory_mode"])
        if not isinstance(memory_mode, str) or memory_mode not in SCREEN_COMPANION_MEMORY_MODES:
            return self.result(False, tr("陪伴记忆写入模式无效。"))
        interval = _parse_screen_interval(payload.get("interval", current["screen_companion_interval"]))
        if interval is None:
            return self.result(False, tr("互动间隔应在 {MIN_SCREEN_INTERVAL}–{MAX_SCREEN_INTERVAL} 秒之间。", MIN_SCREEN_INTERVAL=MIN_SCREEN_INTERVAL, MAX_SCREEN_INTERVAL=MAX_SCREEN_INTERVAL))
        style = payload.get("style", current["screen_companion_style"])
        if not isinstance(style, str) or style not in SCREEN_COMPANION_STYLES:
            return self.result(False, tr("回复风格无效。"))
        bubble_duration = _parse_strict_int(
            payload.get("bubble_duration", current["screen_companion_bubble_duration"]),
            MIN_BUBBLE_DURATION, MAX_BUBBLE_DURATION,
        )
        if bubble_duration is None:
            return self.result(False, tr("气泡停留时间应为 {MIN_BUBBLE_DURATION}–{MAX_BUBBLE_DURATION} 秒的整数。", MIN_BUBBLE_DURATION=MIN_BUBBLE_DURATION, MAX_BUBBLE_DURATION=MAX_BUBBLE_DURATION))
        random_interval = _parse_bool(
            payload.get("random_interval", current["screen_companion_random_interval"]),
            default=current["screen_companion_random_interval"],
        )
        interval_min = _parse_strict_int(
            payload.get("interval_min", current["screen_companion_interval_min"]),
            MIN_SCREEN_INTERVAL, MAX_SCREEN_INTERVAL,
        )
        if interval_min is None:
            return self.result(False, tr("随机互动间隔的最短时间应为 {MIN_SCREEN_INTERVAL}–{MAX_SCREEN_INTERVAL} 秒的整数。", MIN_SCREEN_INTERVAL=MIN_SCREEN_INTERVAL, MAX_SCREEN_INTERVAL=MAX_SCREEN_INTERVAL))
        interval_max = _parse_strict_int(
            payload.get("interval_max", current["screen_companion_interval_max"]),
            MIN_SCREEN_INTERVAL, MAX_SCREEN_INTERVAL,
        )
        if interval_max is None:
            return self.result(False, tr("随机互动间隔的最长时间应为 {MIN_SCREEN_INTERVAL}–{MAX_SCREEN_INTERVAL} 秒的整数。", MIN_SCREEN_INTERVAL=MIN_SCREEN_INTERVAL, MAX_SCREEN_INTERVAL=MAX_SCREEN_INTERVAL))
        if interval_min > interval_max:
            return self.result(False, tr("随机互动间隔的最短时间不能大于最长时间。"))
        skip_fullscreen = _parse_bool(
            payload.get("skip_fullscreen", current["screen_companion_skip_fullscreen"]),
            default=current["screen_companion_skip_fullscreen"],
        )
        ignore = payload.get("ignore", current["screen_companion_ignore"])
        if not isinstance(ignore, str) or len(ignore) > 500 or any(ord(c) < 32 and c not in "\t\n\r" for c in ignore):
            return self.result(False, tr("隐私屏蔽关键词格式无效。"))
        ignore = ignore.strip()
        updates = {
            "screen_companion_enabled": enabled,
            "screen_companion_mode": mode,
            "screen_companion_memory_mode": memory_mode,
            "screen_companion_interval": interval,
            "screen_companion_style": style,
            "screen_companion_bubble_duration": bubble_duration,
            "screen_companion_random_interval": random_interval,
            "screen_companion_interval_min": interval_min,
            "screen_companion_interval_max": interval_max,
            "screen_companion_skip_fullscreen": skip_fullscreen,
            "screen_companion_ignore": ignore,
        }
        old = {key: self.settings.value(key) for key in updates}
        for key, value in updates.items():
            self.settings.setValue(key, value)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            for key, value in old.items():
                if value is None:
                    self.settings.remove(key)
                else:
                    self.settings.setValue(key, value)
            return self.result(False, tr("设置未能保存，请检查本地目录是否可写。"))
        current = self.current()
        snap = json.dumps(current, ensure_ascii=False)
        self.screenCompanionChanged.emit(snap)
        self.changed.emit(snap)
        return self.result(True, tr("屏幕陪伴设置已保存并生效。"), preferences=current)

    @Slot(result=str)
    def triggerScreenCompanionNow(self):
        if self.desktop is None:
            return self.result(False, tr("桌面角色尚未启动，请启动桌面应用后体验。"))
        started = bool(self.desktop.trigger_screen_companion_now())
        if started:
            return self.result(True, tr("流萤正在看你的屏幕，马上在桌面气泡里回复你…"))
        return self.result(False, tr("当前未能触发看屏互动（可能正在处理或命中隐私窗口）。"))

    def desktop_result(self):
        if self.desktop.settings.status() != QSettings.Status.NoError:
            return self.result(False, tr("当前已生效，但未能保存桌面角色设置。"))
        self.changed.emit(self.snapshot())
        return self.result(True, tr("已保存并生效。"))

    @Slot(result=str)
    def openDataFolder(self):
        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.root.resolve())))
        return self.result(opened, tr("已打开数据目录。") if opened else tr("无法打开数据目录。"))

    def result(self, ok, message, *, preferences=None):
        return json.dumps({
            "ok": ok,
            "message": message,
            "preferences": self.current() if preferences is None else preferences,
        }, ensure_ascii=False)
