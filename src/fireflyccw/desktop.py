"""Small Live2D desktop host, independent of Agent and memory execution."""

from __future__ import annotations

import gc
import html
import json
import logging
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from .i18n import apply_saved_language, tr

if sys.platform == "win32":
    import ctypes.wintypes
else:
    ctypes = None

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QLockFile,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSettings,
    QThreadPool,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from fireflyccw import platform_support
from fireflyccw.live2d.server import AssetServer
from fireflyccw.preferences import COLOR_PRESETS
from fireflyccw.runtime import DATA_ROOT, PROJECT_ROOT, make_screen_companion_model
from fireflyccw.screen_companion import ScreenCompanionController
from fireflyccw.usage import TokenUsageStore

logger = logging.getLogger(__name__)


def _packaged_bundle_root(executable: str | Path | None = None) -> Path | None:
    executable_path = Path(executable or sys.executable).resolve()
    for candidate in (executable_path.parent.parent.parent, executable_path.parent.parent):
        if (candidate / "app").is_dir() and (
            (candidate / "start-fireflyccw.cmd").is_file()
            or (candidate / "app" / "runtime-launcher.cmd").is_file()
        ):
            return candidate
    return None


def _restart_command(*, executable: str | Path | None = None, platform: str | None = None) -> list[str]:
    current_platform = sys.platform if platform is None else platform
    bundle_root = _packaged_bundle_root(executable)
    if current_platform == "win32" and bundle_root is not None:
        if (bundle_root / "app" / "pending-wheel.txt").is_file() and (
            bundle_root / "start-fireflyccw.cmd"
        ).is_file():
            return ["cmd.exe", "/c", str(bundle_root / "start-fireflyccw.cmd")]
    return [str(executable or sys.executable), "-m", "fireflyccw.cli", "desktop"]


AVATAR_PNG = Path(__file__).resolve().parent / "conversation" / "web" / "assets" / "firefly_avatar.png"
# i18n: not-user-visible — catalogue keys, translated where the menu renders them.
MOOD_ITEMS = [
    ("默认", "idle"),
    ("开心", "happy"),
    ("思考", "thinking"),
    ("难受", "sad"),
    ("生气", "angry"),
    ("鄙夷", "disdain"),
    ("哭泣", "cry"),
    ("流汗", "sweat"),
    ("呆愣", "blank"),
    ("猫耳", "cat"),
    ("墨镜", "sunglasses"),
]
# i18n: not-user-visible — catalogue keys, translated where the menu renders them.
ACTION_ITEMS = [
    ("点燃星海", "ignite"),
    ("笑一笑", "smile"),
    ("一起看", "watch"),
    ("很可爱", "cute"),
]
# i18n: not-user-visible — catalogue keys, translated where the menu renders them.
MIRROR_ITEMS = [
    ("自动", "auto", "根据屏幕左右区域自动镜像"),
    ("默认", "normal", "固定保持默认朝向"),
    ("镜像", "mirrored", "手动固定为水平镜像"),
]
PERSISTENT_MOODS = frozenset({"idle", "thinking", "cat", "sunglasses"})
ACTION_RESET_MS = {
    "ignite": 3200,
    "smile": 11000,
    "watch": 12200,
    "cute": 11000,
}
DEFAULT_MOOD_RESET_MS = 7200

MENU_THEMES = {
    "dark": {
        "card": "#101622",
        "border": "rgba(226, 240, 248, 0.15)",
        "divider": "rgba(226, 240, 248, 0.08)",
        "ink": "#f1f5f4",
        "ink_secondary": "#b7c4ce",
        "muted": "#92a29f",
        "surface": "#161f2e",
        "hover": "#1d283a",
        "active_bg": "rgba(92, 229, 194, 0.14)",
        "active_border": "rgba(92, 229, 194, 0.36)",
        "accent": "#5ce5c2",
        "primary_bg": "rgba(92, 229, 194, 0.13)",
        "primary_hover": "rgba(92, 229, 194, 0.22)",
        "primary_top": "#77efd0",
        "primary_bottom": "#4fd5b4",
        "primary_hover_top": "#8af4d8",
        "primary_hover_bottom": "#5be1bf",
        "primary_fg": "#071c16",
        "tray": "rgba(255, 255, 255, 0.032)",
        "tray_border": "rgba(226, 240, 248, 0.06)",
        "danger": "#eb7c73",
        "danger_hover": "rgba(235, 124, 115, 0.12)",
        "ring": "#5ce5c2",
        "shadow": QColor(5, 10, 12, 165),
    },
    "light": {
        "card": "#f9f7f2",
        "border": "rgba(23, 29, 27, 0.14)",
        "divider": "rgba(23, 29, 27, 0.075)",
        "ink": "#171d1b",
        "ink_secondary": "#414d49",
        "muted": "#68756d",
        "surface": "#f2eee6",
        "hover": "#ebe6db",
        "active_bg": "rgba(20, 132, 104, 0.10)",
        "active_border": "rgba(20, 132, 104, 0.28)",
        "accent": "#148468",
        "primary_bg": "rgba(20, 132, 104, 0.10)",
        "primary_hover": "rgba(20, 132, 104, 0.18)",
        "primary_top": "#27a982",
        "primary_bottom": "#0f765e",
        "primary_hover_top": "#35bd94",
        "primary_hover_bottom": "#16866c",
        "primary_fg": "#ffffff",
        "tray": "rgba(23, 29, 27, 0.035)",
        "tray_border": "rgba(23, 29, 27, 0.06)",
        "danger": "#b83f37",
        "danger_hover": "rgba(184, 63, 55, 0.09)",
        "ring": "#148468",
        "shadow": QColor(23, 29, 27, 48),
    },
}


def _rgba(hex_color: str, alpha: float) -> str:
    color = QColor(hex_color)
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {alpha:.2f})"


def _accent_foreground(accent: str) -> str:
    color = QColor(accent)

    def channel(value: int) -> float:
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * channel(color.red()) + 0.7152 * channel(color.green()) + 0.0722 * channel(color.blue())
    dark_contrast = (luminance + 0.05) / 0.05
    light_contrast = 1.05 / (luminance + 0.05)
    return "#071c16" if dark_contrast >= light_contrast else "#ffffff"


def resolve_menu_theme(theme: str, *, accent: str = "") -> dict:
    resolved = dict(MENU_THEMES["light" if theme == "light" else "dark"])
    if not isinstance(accent, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", accent):
        return resolved
    color = QColor(accent)
    hover = color.lighter(118 if theme == "light" else 125).name()
    resolved.update({
        "accent": accent.lower(),
        "ring": accent.lower(),
        "active_bg": _rgba(accent, 0.10 if theme == "light" else 0.14),
        "active_border": _rgba(accent, 0.28 if theme == "light" else 0.36),
        "primary_bg": _rgba(accent, 0.10 if theme == "light" else 0.13),
        "primary_hover": _rgba(hover, 0.18 if theme == "light" else 0.22),
        "primary_top": color.lighter(112).name(),
        "primary_bottom": color.darker(106).name(),
        "primary_hover_top": color.lighter(124).name(),
        "primary_hover_bottom": color.darker(100).name(),
        "primary_fg": _accent_foreground(accent),
    })
    return resolved


def _rounded_avatar_pixmap(size: int, ring_color: str) -> QPixmap:
    dpr = 2
    px = size * dpr
    canvas = QPixmap(px, px)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    margin = 2 * dpr
    inner = QRect(margin, margin, px - margin * 2, px - margin * 2)
    clip = QPainterPath()
    clip.addEllipse(inner)
    if AVATAR_PNG.is_file():
        src = QPixmap(str(AVATAR_PNG))
        if not src.isNull():
            painter.save()
            painter.setClipPath(clip)
            scaled = src.scaled(
                inner.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = (scaled.width() - inner.width()) // 2
            sy = (scaled.height() - inner.height()) // 2
            painter.drawPixmap(inner.topLeft(), scaled, QRect(sx, sy, inner.width(), inner.height()))
            painter.restore()
    pen = QPen(QColor(ring_color))
    pen.setWidthF(1.6 * dpr)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(inner)
    painter.end()
    canvas.setDevicePixelRatio(dpr)
    return canvas


class _DesktopMenuCanvas(QWidget):
    """Paint the desktop menu's glass card, leaving the controls to Qt."""

    def set_theme(self, theme: str, accent: str):
        self.theme_name = "light" if theme == "light" else "dark"
        self.accent = QColor(accent)
        self.update()

    def __init__(self, parent=None, *, theme: str = "dark", accent: str = "#5ce5c2"):
        super().__init__(parent)
        self.theme_name = theme if theme in {"dark", "light"} else "dark"
        self.accent = QColor(accent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event):
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        if rect.width() <= 0 or rect.height() <= 0:
            return
        path = QPainterPath()
        path.addRoundedRect(rect, 16.0, 16.0)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = self.theme_name == "dark"
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, QColor(18, 26, 40, 242) if dark else QColor(253, 251, 247, 248))
        gradient.setColorAt(1, QColor(12, 18, 29, 246) if dark else QColor(246, 242, 234, 250))
        painter.fillPath(path, gradient)
        glow = QRadialGradient(18, 12, max(72.0, self.width() * 0.62))
        glow_color = QColor(self.accent)
        glow_color.setAlpha(28 if dark else 18)
        glow.setColorAt(0, glow_color)
        glow.setColorAt(1, QColor(0, 0, 0, 0))
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(self.rect(), glow)
        painter.restore()
        border = QColor(self.accent)
        border.setAlpha(102 if dark else 82)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.setPen(QPen(QColor(255, 255, 255, 34 if dark else 105), 1.0))
        painter.drawLine(QPointF(17, 1.5), QPointF(self.width() - 17, 1.5))
        painter.end()


class FireflyDesktopMenu(QWidget):
    """Floating themed quick-action card for the Live2D desktop companion."""

    _CARD_WIDTH = 228
    _OUTER_MARGINS = (14, 14, 14, 18)

    def __init__(self, owner: Live2DWindow, theme: str = "dark", accent: str = ""):
        super().__init__(owner)
        self.owner = owner
        self.theme_name = "light" if theme == "light" else "dark"
        self.accent = accent
        self.mood_buttons: dict[str, QPushButton] = {}
        self.mirror_buttons: dict[str, QPushButton] = {}
        self._mood_labels = {mood: label for label, mood in MOOD_ITEMS + ACTION_ITEMS}
        self._active_mood = getattr(owner, "current_mood", "idle")
        preferences = getattr(getattr(owner, "conversation_window", None), "preferences", None)
        if preferences is not None:
            preferences.languageChanged.connect(self.retranslate)
        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(350)
        self.sync_timer.timeout.connect(self._poll_mood)
        self.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._build_ui()

    def _build_ui(self):
        t = resolve_menu_theme(self.theme_name, accent=self.accent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(*self._OUTER_MARGINS)
        outer.setSpacing(0)

        card = _DesktopMenuCanvas(self, theme=self.theme_name, accent=t["accent"])
        card.setObjectName("desktopMenuCanvas")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(22)
        shadow.setOffset(0, 6)
        shadow.setColor(t["shadow"])
        card.setGraphicsEffect(shadow)
        self.shadow = shadow
        self.card = card
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(1, 0, 1, 0)
        header.setSpacing(6)
        avatar = QLabel(card)
        avatar.setFixedSize(22, 22)
        avatar.setPixmap(_rounded_avatar_pixmap(22, t["ring"]))
        self.avatar = avatar
        header.addWidget(avatar)
        self.name_label = QLabel("", card)
        self.name_label.setObjectName("menuTitle")
        header.addWidget(self.name_label)
        badge = QLabel("CCW", card)
        badge.setObjectName("menuBadge")
        header.addWidget(badge)
        header.addStretch(1)
        self.status_label = QLabel(self._mood_label(self._active_mood), card)
        self.status_label.setObjectName("menuStatus")
        header.addWidget(self.status_label)
        layout.addLayout(header)

        self.primary_btn = QPushButton("", card)
        self.primary_btn.setObjectName("menuPrimaryBtn")
        self.primary_btn.setFixedHeight(32)
        self.primary_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.primary_btn.clicked.connect(self._open_conversation)
        layout.addWidget(self.primary_btn)

        companion_row = QHBoxLayout()
        companion_row.setContentsMargins(0, 0, 0, 0)
        companion_row.setSpacing(6)
        self.look_btn = QPushButton("", card)
        self.look_btn.setObjectName("menuSmallBtn")
        self.look_btn.setFixedHeight(28)
        self.look_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.look_btn.clicked.connect(self._look_screen_now)
        companion_on = getattr(self.owner, "is_screen_companion_active", lambda: False)()
        self.companion_btn = QPushButton("", card)
        self.companion_btn.setObjectName("menuChip")
        self.companion_btn.setFixedHeight(28)
        self.companion_btn.setProperty("active", companion_on)
        self.companion_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.companion_btn.clicked.connect(self._toggle_screen_companion)
        companion_row.addWidget(self.look_btn, 1)
        companion_row.addWidget(self.companion_btn, 1)
        layout.addLayout(companion_row)

        self.section_labels: list[tuple[QLabel, str]] = []
        for title, items, columns in (("表情", MOOD_ITEMS, 4), ("动作", ACTION_ITEMS, 2)):  # i18n: not-user-visible — catalogue keys
            section_layout = QVBoxLayout()
            section_layout.setContentsMargins(0, 0, 0, 0)
            section_layout.setSpacing(4)
            section = QLabel("", card)
            section.setObjectName("menuSectionLabel")
            self.section_labels.append((section, title))
            section_layout.addWidget(section)
            section_layout.addWidget(self._chip_tray(card, items, columns))
            layout.addLayout(section_layout)

        scale_row = QHBoxLayout()
        scale_row.setContentsMargins(0, 0, 0, 0)
        scale_row.setSpacing(6)
        self.size_title = QLabel("", card)
        self.size_title.setObjectName("menuControlLabel")
        scale_row.addWidget(self.size_title)
        scale_row.addStretch(1)
        stepper = QFrame(card)
        stepper.setObjectName("menuStepper")
        stepper.setFixedHeight(26)
        stepper.setFixedWidth(116)
        stepper_layout = QHBoxLayout(stepper)
        stepper_layout.setContentsMargins(2, 2, 2, 2)
        stepper_layout.setSpacing(0)
        self.shrink_btn = QPushButton("−", stepper)
        self.shrink_btn.setObjectName("menuStepperBtn")
        self.shrink_btn.setFixedSize(28, 22)
        self.shrink_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.shrink_btn.clicked.connect(lambda: self._scale_by(1 / 1.15))
        self.size_label = QLabel(f"{self.owner.width()}px", stepper)
        self.size_label.setObjectName("menuSizeLabel")
        self.size_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.grow_btn = QPushButton("+", stepper)
        self.grow_btn.setObjectName("menuStepperBtn")
        self.grow_btn.setFixedSize(28, 22)
        self.grow_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.grow_btn.clicked.connect(lambda: self._scale_by(1.15))
        stepper_layout.addWidget(self.shrink_btn)
        stepper_layout.addWidget(self.size_label, 1)
        stepper_layout.addWidget(self.grow_btn)
        scale_row.addWidget(stepper)
        layout.addLayout(scale_row)

        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(6)
        self.theme_title = QLabel("", card)
        self.theme_title.setObjectName("menuControlLabel")
        theme_row.addWidget(self.theme_title)
        theme_row.addStretch(1)
        theme_switch = QFrame(card)
        theme_switch.setObjectName("menuStepper")
        theme_switch.setFixedHeight(26)
        theme_switch.setFixedWidth(116)
        theme_layout = QHBoxLayout(theme_switch)
        theme_layout.setContentsMargins(2, 2, 2, 2)
        theme_layout.setSpacing(2)
        self.dark_theme_btn = QPushButton("", theme_switch)
        self.dark_theme_btn.setObjectName("menuThemeBtn")
        self.dark_theme_btn.setFixedHeight(20)
        self.dark_theme_btn.setProperty("active", self.theme_name == "dark")
        self.dark_theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dark_theme_btn.clicked.connect(lambda: self._set_theme("dark"))
        self.light_theme_btn = QPushButton("", theme_switch)
        self.light_theme_btn.setObjectName("menuThemeBtn")
        self.light_theme_btn.setFixedHeight(20)
        self.light_theme_btn.setProperty("active", self.theme_name == "light")
        self.light_theme_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.light_theme_btn.clicked.connect(lambda: self._set_theme("light"))
        theme_layout.addWidget(self.dark_theme_btn, 1)
        theme_layout.addWidget(self.light_theme_btn, 1)
        theme_row.addWidget(theme_switch)
        layout.addLayout(theme_row)

        mirror_row = QHBoxLayout()
        mirror_row.setContentsMargins(0, 0, 0, 0)
        mirror_row.setSpacing(6)
        self.mirror_title = QLabel("", card)
        self.mirror_title.setObjectName("menuControlLabel")
        mirror_row.addWidget(self.mirror_title)
        mirror_row.addStretch(1)
        mirror_switch = QFrame(card)
        mirror_switch.setObjectName("menuStepper")
        mirror_switch.setFixedHeight(26)
        mirror_switch.setFixedWidth(136)
        mirror_layout = QHBoxLayout(mirror_switch)
        mirror_layout.setContentsMargins(2, 2, 2, 2)
        mirror_layout.setSpacing(2)
        active_mirror_mode = getattr(self.owner, "mirror_mode", "auto")
        self.mirror_text: dict[str, tuple[str, str]] = {}
        for label, mode, tip in MIRROR_ITEMS:
            btn = QPushButton("", mirror_switch)
            btn.setObjectName("menuThemeBtn")
            btn.setFixedHeight(20)
            btn.setProperty("active", active_mirror_mode == mode)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, value=mode: self._set_mirror_mode(value))
            self.mirror_buttons[mode] = btn
            self.mirror_text[mode] = (label, tip)
            mirror_layout.addWidget(btn, 1)
        mirror_row.addWidget(mirror_switch)
        layout.addLayout(mirror_row)

        quick_row = QHBoxLayout()
        quick_row.setContentsMargins(0, 0, 0, 0)
        quick_row.setSpacing(6)
        self.top_btn = QPushButton("", card)
        self.top_btn.setObjectName("menuChip")
        self.top_btn.setFixedHeight(26)
        self.top_btn.setProperty("active", bool(self.owner.always_on_top))
        self.top_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.top_btn.clicked.connect(self._toggle_on_top)
        self.reset_btn = QPushButton("", card)
        self.reset_btn.setObjectName("menuSmallBtn")
        self.reset_btn.setFixedHeight(26)
        self.reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_btn.clicked.connect(self._reset_position)
        quick_row.addWidget(self.top_btn, 1)
        quick_row.addWidget(self.reset_btn, 1)
        layout.addLayout(quick_row)

        layout.addWidget(self._divider(card))
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(6)
        self.restart_btn = QPushButton("", card)
        self.restart_btn.setObjectName("menuFooterBtn")
        self.restart_btn.setFixedHeight(26)
        self.restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restart_btn.clicked.connect(self._restart)
        self.quit_btn = QPushButton("", card)
        self.quit_btn.setObjectName("menuDangerBtn")
        self.quit_btn.setFixedHeight(26)
        self.quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quit_btn.clicked.connect(self._quit)
        footer.addWidget(self.restart_btn, 1)
        footer.addWidget(self.quit_btn, 1)
        layout.addLayout(footer)

        outer.addWidget(card)
        self.setStyleSheet(self._stylesheet(t))
        self.setFixedWidth(self._CARD_WIDTH + self._OUTER_MARGINS[0] + self._OUTER_MARGINS[2])
        self.retranslate()
        self.adjustSize()

    def retranslate(self) -> None:
        """Re-apply the active language to every label and action in the card."""
        self.name_label.setText(tr("流萤"))
        self.status_label.setText(self._mood_label(self._active_mood))
        self.primary_btn.setText(tr("打开对话"))
        self.look_btn.setText(tr("看看屏幕"))
        self.look_btn.setToolTip(tr("让流萤看一眼当前屏幕并搭话"))
        self.companion_btn.setText(tr("屏幕陪伴"))
        self.companion_btn.setToolTip(tr("开启或暂停自动屏幕陪伴互动"))
        for label, title in self.section_labels:
            label.setText(tr(title))
        for mood, button in self.mood_buttons.items():
            button.setText(tr(self._mood_labels.get(mood, "")))
        self.size_title.setText(tr("大小"))
        self.shrink_btn.setToolTip(tr("缩小"))
        self.grow_btn.setToolTip(tr("放大"))
        self.theme_title.setText(tr("主题"))
        self.dark_theme_btn.setText(tr("深色"))
        self.light_theme_btn.setText(tr("明亮"))
        self.mirror_title.setText(tr("朝向"))
        for mode, button in self.mirror_buttons.items():
            label, tip = self.mirror_text[mode]
            button.setText(tr(label))
            button.setToolTip(tr(tip))
        self.top_btn.setText(tr("置顶"))
        self.reset_btn.setText(tr("归位"))
        self.restart_btn.setText(tr("重启"))
        self.quit_btn.setText(tr("退出"))
        self.adjustSize()

    def _chip_tray(self, parent, items, columns):
        tray = QFrame(parent)
        tray.setObjectName("menuTray")
        tray_layout = QVBoxLayout(tray)
        tray_layout.setContentsMargins(6, 6, 6, 6)
        tray_layout.setSpacing(3)
        for start in range(0, len(items), columns):
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(3)
            for label, mood in items[start:start + columns]:
                btn = QPushButton(tr(label), tray)
                btn.setObjectName("menuChip")
                btn.setFixedHeight(26)
                btn.setProperty("active", mood == self.owner.current_mood)
                btn.setEnabled(self.owner.ready)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _checked=False, value=mood: self._pick_mood(value))
                self.mood_buttons[mood] = btn
                row.addWidget(btn, 1)
            tray_layout.addLayout(row)
        return tray

    @staticmethod
    def _mood_label(mood: str) -> str:
        return tr({mood: label for label, mood in MOOD_ITEMS + ACTION_ITEMS}.get(mood, ""))

    @staticmethod
    def _divider(parent) -> QFrame:
        line = QFrame(parent)
        line.setObjectName("menuDivider")
        line.setFixedHeight(1)
        return line

    @staticmethod
    def _stylesheet(t: dict) -> str:
        return f"""
            #desktopMenuCanvas {{
                font-family: "Microsoft YaHei UI", "Segoe UI Variable Text", "Segoe UI", sans-serif;
            }}
            #menuTitle {{ color: {t["ink"]}; font-size: 13px; font-weight: 600; }}
            #menuBadge {{ color: {t["muted"]}; background: {t["active_bg"]}; border-radius: 5px; padding: 2px 5px; font-size: 9px; font-weight: 600; }}
            #menuStatus {{ color: {t["muted"]}; font-size: 10px; font-weight: 500; }}
            #menuPrimaryBtn {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t["primary_top"]}, stop:1 {t["primary_bottom"]}); color: {t["primary_fg"]}; border: 1px solid {t["primary_bottom"]}; border-radius: 10px; padding: 4px 8px; font-size: 12.5px; font-weight: 700; }}
            #menuPrimaryBtn:hover {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t["primary_hover_top"]}, stop:1 {t["primary_hover_bottom"]}); }}
            #menuTray {{ background: {t["tray"]}; border: 1px solid {t["tray_border"]}; border-radius: 11px; }}
            #menuSectionLabel, #menuControlLabel {{ color: {t["muted"]}; font-size: 10.5px; font-weight: 600; }}
            #menuChip, #menuSmallBtn, #menuFooterBtn, #menuDangerBtn {{ background: {t["surface"]}; color: {t["ink_secondary"]}; border: 1px solid transparent; border-radius: 8px; padding: 3px 5px; font-size: 11.5px; font-weight: 500; }}
            #menuChip:hover:enabled, #menuSmallBtn:hover, #menuFooterBtn:hover {{ background: {t["hover"]}; color: {t["ink"]}; }}
            #menuChip:disabled {{ color: {t["muted"]}; }}
            #menuChip[active="true"] {{ background: {t["active_bg"]}; border-color: {t["active_border"]}; color: {t["accent"]}; font-weight: 600; }}
            #menuStepper {{ background: {t["surface"]}; border: 1px solid {t["divider"]}; border-radius: 8px; }}
            #menuStepperBtn {{ background: transparent; color: {t["ink_secondary"]}; border: none; border-radius: 6px; font-size: 14px; font-weight: 600; }}
            #menuStepperBtn:hover {{ background: {t["hover"]}; color: {t["ink"]}; }}
            #menuThemeBtn {{ background: transparent; color: {t["ink_secondary"]}; border: 1px solid transparent; border-radius: 6px; padding: 0 4px; font-size: 11px; font-weight: 500; }}
            #menuThemeBtn:hover {{ background: {t["hover"]}; color: {t["ink"]}; }}
            #menuThemeBtn[active="true"] {{ background: {t["active_bg"]}; border-color: {t["active_border"]}; color: {t["accent"]}; font-weight: 600; }}
            #menuSizeLabel {{ color: {t["ink_secondary"]}; font-size: 11px; font-weight: 500; }}
            #menuDivider {{ background: {t["divider"]}; border: none; }}
            #menuFooterBtn, #menuDangerBtn {{ background: transparent; border: none; color: {t["muted"]}; }}
            #menuFooterBtn:hover {{ background: {t["surface"]}; color: {t["ink"]}; }}
            #menuDangerBtn {{ color: {t["danger"]}; }}
            #menuDangerBtn:hover {{ background: {t["danger_hover"]}; color: {t["danger"]}; }}
        """

    def _refresh_style(self, widget: QWidget):
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def _open_conversation(self):
        self.close()
        self.owner.conversation_requested.emit()

    def _poll_mood(self):
        if hasattr(self.owner, "request_mood_sync"):
            self.owner.request_mood_sync()

    def sync_mood(self, mood: str):
        if not isinstance(mood, str) or not mood or mood == self._active_mood:
            return
        self._active_mood = mood
        self.status_label.setText(self._mood_label(mood))
        for key, btn in self.mood_buttons.items():
            btn.setProperty("active", key == mood)
            self._refresh_style(btn)

    def _pick_mood(self, mood: str):
        self.owner.set_mood(mood)
        self.sync_mood(mood)

    def _scale_by(self, factor: float):
        self.owner.scale(factor)
        self.size_label.setText(f"{self.owner.width()}px")

    def apply_theme(self, theme: str, accent: str = ""):
        self.theme_name = "light" if theme == "light" else "dark"
        self.accent = accent
        t = resolve_menu_theme(self.theme_name, accent=self.accent)
        self.card.set_theme(self.theme_name, t["accent"])
        self.shadow.setColor(t["shadow"])
        self.avatar.setPixmap(_rounded_avatar_pixmap(22, t["ring"]))
        self.dark_theme_btn.setProperty("active", self.theme_name == "dark")
        self.light_theme_btn.setProperty("active", self.theme_name == "light")
        self.setStyleSheet(self._stylesheet(t))
        self._refresh_style(self.dark_theme_btn)
        self._refresh_style(self.light_theme_btn)
        for btn in self.mirror_buttons.values():
            self._refresh_style(btn)
        self.card.update()

    def _set_theme(self, theme: str):
        target = "light" if theme == "light" else "dark"
        if hasattr(self.owner, "set_theme"):
            applied = self.owner.set_theme(target)
            target = "light" if applied == "light" else "dark"
        accent = self.owner.current_accent() if hasattr(self.owner, "current_accent") else self.accent
        self.apply_theme(target, accent=accent)

    def sync_mirror_mode(self, mode: str):
        target = mode if mode in {"auto", "normal", "mirrored"} else "auto"
        for key, btn in self.mirror_buttons.items():
            btn.setProperty("active", key == target)
            self._refresh_style(btn)

    def _set_mirror_mode(self, mode: str):
        if hasattr(self.owner, "set_mirror_mode"):
            applied = self.owner.set_mirror_mode(mode)
            self.sync_mirror_mode(applied)

    def _toggle_on_top(self):
        enabled = not self.owner.always_on_top
        self.owner.set_always_on_top(enabled)
        self.top_btn.setProperty("active", enabled)
        self._refresh_style(self.top_btn)

    def _look_screen_now(self):
        owner = self.owner
        self.close()
        QTimer.singleShot(40, owner.trigger_screen_companion_now)

    def _toggle_screen_companion(self):
        enabled = self.owner.toggle_screen_companion()
        self.companion_btn.setProperty("active", enabled)
        self._refresh_style(self.companion_btn)

    def _reset_position(self):
        self.owner.reset_position()
        self.close()

    def _restart(self):
        owner = self.owner
        self.close()
        QTimer.singleShot(0, owner.restart)

    def _quit(self):
        owner = self.owner
        self.close()
        QTimer.singleShot(0, owner.close)

    def popup_at(self, global_pos: QPoint):
        self.adjustSize()
        screen = QApplication.screenAt(global_pos) or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        w, h = self.width(), self.height()
        owner_geo = self.owner.frameGeometry()
        gap = 6
        min_x, max_x = geo.left(), max(geo.left(), geo.right() - w + 1)
        min_y, max_y = geo.top(), max(geo.top(), geo.bottom() - h + 1)
        outer_left, _, outer_right, _ = self._OUTER_MARGINS
        right_x = owner_geo.right() - outer_left + gap
        left_x = owner_geo.left() - w + outer_right - gap
        if min_x <= right_x <= max_x:
            x = right_x
        elif min_x <= left_x <= max_x:
            x = left_x
        else:
            x = global_pos.x() - w // 2
        y = max(owner_geo.top(), global_pos.y() - 24)
        self.move(max(min_x, min(x, max_x)), max(min_y, min(y, max_y)))
        self.show()
        self.activateWindow()
        self.sync_timer.start()

    def hideEvent(self, event):
        self.sync_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.sync_timer.stop()
        super().closeEvent(event)


class _BubbleCanvas(QWidget):
    """Paint the bubble and its directional tail as one antialiased path."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tail_direction = "bottom"
        self.tail_anchor = 0.5
        self.theme_name = "dark"
        self.accent = QColor("#5ce5c2")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def set_theme(self, theme: str, accent: str):
        self.theme_name = theme if theme in {"dark", "light"} else "dark"
        self.accent = QColor(accent)
        self.update()

    def set_tail(self, direction: str, anchor: float):
        normalized = direction if direction in {"bottom", "left", "right"} else "bottom"
        anchor_value = float(anchor)
        if normalized == self.tail_direction and abs(anchor_value - self.tail_anchor) < 0.5:
            return
        self.tail_direction = normalized
        self.tail_anchor = anchor_value
        self.update()

    @staticmethod
    def _clamp(value: float, low: float, high: float) -> float:
        return max(low, min(value, high))

    def _path(self) -> QPainterPath:
        width, height = float(self.width()), float(self.height())
        radius, tail_width, tail_height = 16.0, 14.0, 8.0
        left, top, right, bottom = 2.0, 2.0, width - 2.0, height - 2.0
        if right <= left or bottom <= top:
            return QPainterPath()
        radius = min(radius, (right - left) / 2, (bottom - top) / 2)
        if self.tail_direction == "bottom":
            body_left, body_right, body_bottom = left, right, bottom - tail_height
            anchor = self._clamp(self.tail_anchor, body_left + radius + tail_width / 2, body_right - radius - tail_width / 2)
            path = QPainterPath()
            path.moveTo(body_left + radius, top)
            path.lineTo(body_right - radius, top)
            path.cubicTo(body_right - 0.45 * radius, top, body_right, top + 0.45 * radius, body_right, top + radius)
            path.lineTo(body_right, body_bottom - radius)
            path.cubicTo(body_right, body_bottom - 0.45 * radius, body_right - 0.45 * radius, body_bottom, body_right - radius, body_bottom)
            path.lineTo(anchor + tail_width / 2, body_bottom)
            path.cubicTo(anchor + tail_width / 2 - 1, body_bottom + 1.5, anchor + 3, bottom - 1.5, anchor, bottom)
            path.cubicTo(anchor - 3, bottom - 1.5, anchor - tail_width / 2 + 1, body_bottom + 1.5, anchor - tail_width / 2, body_bottom)
            path.lineTo(body_left + radius, body_bottom)
            path.cubicTo(body_left + 0.45 * radius, body_bottom, body_left, body_bottom - 0.45 * radius, body_left, body_bottom - radius)
            path.lineTo(body_left, top + radius)
            path.cubicTo(body_left, top + 0.45 * radius, body_left + 0.45 * radius, top, body_left + radius, top)
            path.closeSubpath()
            return path

        body_left = left + tail_height if self.tail_direction == "left" else left
        body_right = right - tail_height if self.tail_direction == "right" else right
        anchor = self._clamp(self.tail_anchor, top + radius + tail_width / 2, bottom - radius - tail_width / 2)
        path = QPainterPath()
        path.moveTo(body_left + radius, top)
        path.lineTo(body_right - radius, top)
        path.cubicTo(body_right - 0.45 * radius, top, body_right, top + 0.45 * radius, body_right, top + radius)
        if self.tail_direction == "right":
            path.lineTo(body_right, anchor - tail_width / 2)
            path.cubicTo(body_right + 1.5, anchor - tail_width / 2 + 1, right - 1.5, anchor - 3, right, anchor)
            path.cubicTo(right - 1.5, anchor + 3, body_right + 1.5, anchor + tail_width / 2 - 1, body_right, anchor + tail_width / 2)
        path.lineTo(body_right, bottom - radius)
        path.cubicTo(body_right, bottom - 0.45 * radius, body_right - 0.45 * radius, bottom, body_right - radius, bottom)
        path.lineTo(body_left + radius, bottom)
        path.cubicTo(body_left + 0.45 * radius, bottom, body_left, bottom - 0.45 * radius, body_left, bottom - radius)
        if self.tail_direction == "left":
            path.lineTo(body_left, anchor + tail_width / 2)
            path.cubicTo(body_left - 1.5, anchor + tail_width / 2 - 1, left + 1.5, anchor + 3, left, anchor)
            path.cubicTo(left + 1.5, anchor - 3, body_left - 1.5, anchor - tail_width / 2 + 1, body_left, anchor - tail_width / 2)
        path.lineTo(body_left, top + radius)
        path.cubicTo(body_left, top + 0.45 * radius, body_left + 0.45 * radius, top, body_left + radius, top)
        path.closeSubpath()
        return path

    def paintEvent(self, event):
        path = self._path()
        if path.isEmpty():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        dark = self.theme_name == "dark"
        top_color = QColor(18, 26, 40, 240) if dark else QColor(253, 251, 247, 246)
        bottom_color = QColor(13, 19, 30, 244) if dark else QColor(246, 242, 234, 248)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, top_color)
        gradient.setColorAt(1, bottom_color)
        painter.fillPath(path, gradient)

        glow = QRadialGradient(12, 8, max(48, self.width() * 0.7))
        glow_color = QColor(self.accent)
        glow_color.setAlpha(28 if dark else 20)
        glow.setColorAt(0, glow_color)
        glow.setColorAt(1, QColor(0, 0, 0, 0))
        painter.save()
        painter.setClipPath(path)
        painter.fillRect(self.rect(), glow)
        painter.restore()

        border = QColor(self.accent)
        border.setAlpha(92 if dark else 72)
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.setPen(QPen(QColor(255, 255, 255, 32 if dark else 86), 1.0))
        width, height = float(self.width()), float(self.height())
        radius = min(16.0, (width - 4.0) / 2, (height - 4.0) / 2)
        body_left = 2.0 + (8.0 if self.tail_direction == "left" else 0.0)
        body_right = width - 2.0 - (8.0 if self.tail_direction == "right" else 0.0)
        painter.drawLine(QPointF(body_left + radius, 2.5), QPointF(body_right - radius, 2.5))
        painter.end()


def _darwin_pet_flags(*, always_on_top: bool = True) -> Qt.WindowFlags:
    """Window flags for the pet on macOS.

    ``Qt.Tool`` must not be used: AppKit hides tool windows as soon as the
    application is deactivated, which makes the pet vanish behind other apps.
    """
    flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus
    if always_on_top:
        flags |= Qt.WindowType.WindowStaysOnTopHint
    return flags


def _nswindow(widget) -> object | None:
    """Return the ``NSWindow`` backing ``widget``, or ``None`` when unavailable."""
    if sys.platform != "darwin":
        return None
    # Under the offscreen platform winId() is not an NSView pointer; feeding it
    # to PyObjC would dereference garbage. Only the native Cocoa plugin is safe.
    if QGuiApplication.platformName() != "cocoa":
        return None
    try:
        import objc
        from AppKit import NSView  # noqa: F401 - registers the Objective-C class

        pointer = int(widget.winId())
        if not pointer:
            return None
        view = objc.objc_object(c_void_p=pointer)
        return view.window()
    except Exception:
        return None


def _configure_darwin_window(widget, *, non_activating: bool) -> None:
    """Apply the AppKit window properties the pet and bubble need on macOS."""
    window = _nswindow(widget)
    if window is None:
        return
    try:
        from AppKit import (
            NSFloatingWindowLevel,
            NSWindowCollectionBehaviorCanJoinAllSpaces,
            NSWindowCollectionBehaviorFullScreenAuxiliary,
            NSWindowCollectionBehaviorStationary,
        )

        window.setLevel_(NSFloatingWindowLevel)
        window.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
        )
        window.setHidesOnDeactivate_(False)
        window.setReleasedWhenClosed_(False)
        if non_activating:
            # Keep drag/zoom clicks working even though the window never takes focus.
            window.setIgnoresMouseEvents_(False)
    except Exception:
        logger.warning("Unable to configure the macOS window", exc_info=True)


def _clamp_to_available_screen(widget) -> None:
    """Recenter ``widget`` on the primary screen when it is entirely off-screen."""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return
    frame = widget.frameGeometry()
    if any(s.availableGeometry().intersects(frame) for s in QGuiApplication.screens()):
        return
    clamped = widget.frameGeometry()
    clamped.moveCenter(screen.availableGeometry().center())
    widget.move(clamped.topLeft())


class FireflySpeechBubble(QWidget):
    """Non-activating floating speech bubble anchored beside the desktop companion."""

    reply_requested = Signal(str, str)
    quick_reply_submitted = Signal(str)
    engaged_changed = Signal(bool)
    snooze_requested = Signal(int)

    _OUTER_MARGINS = (18, 18, 18, 22)
    _TAIL_HEIGHT = 8

    def __init__(self, owner: Live2DWindow):
        super().__init__(None)
        self.owner = owner
        self._message = ""
        self._topic = ""
        self._interactive = True
        self._quick_replies = []
        self._waiting = False
        self._pending_user_text = ""
        self._editing = False
        self._engaged = False
        self._hovered = False
        self._duration_ms = 10000
        self._theme_source = None
        self._fade_animation = None
        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.hide)
        self._apply_window_flags(owner.always_on_top)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(*self._OUTER_MARGINS)
        outer.setSpacing(0)

        self.card = _BubbleCanvas(self)
        self.card.setObjectName("speechBubbleCard")
        self.shadow = QGraphicsDropShadowEffect(self.card)
        self.shadow.setBlurRadius(22)
        self.shadow.setOffset(0, 6)
        self.card.setGraphicsEffect(self.shadow)

        layout = QVBoxLayout(self.card)
        layout.setSpacing(8)
        self._card_layout = layout
        self._set_card_margins("bottom")

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.dot = QLabel(self.card)
        self.dot.setObjectName("bubbleAvatar")
        self.dot.setFixedSize(20, 20)
        self.title = QLabel(tr("流萤"), self.card)
        self.title.setObjectName("bubbleTitle")
        self.topic_label = QLabel("", self.card)
        self.topic_label.setObjectName("bubbleTopic")
        self.topic_label.setVisible(False)
        self.close_btn = QPushButton("×", self.card)
        self.close_btn.setObjectName("bubbleClose")
        self.close_btn.setFixedSize(22, 22)
        self.close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_btn.setToolTip(tr("关闭"))
        self.close_btn.clicked.connect(self.hide)
        head.addWidget(self.dot)
        head.addWidget(self.title)
        head.addWidget(self.topic_label)
        head.addStretch(1)
        head.addWidget(self.close_btn)
        layout.addLayout(head)

        self.body = QLabel("", self.card)
        self.body.setObjectName("bubbleBody")
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.body.setWordWrap(True)
        layout.addWidget(self.body)

        self.quick_replies = QWidget(self.card)
        self.quick_reply_layout = QGridLayout(self.quick_replies)
        self.quick_reply_layout.setContentsMargins(0, 0, 0, 0)
        self.quick_reply_layout.setHorizontalSpacing(5)
        self.quick_reply_layout.setVerticalSpacing(5)
        self.quick_replies.setVisible(False)
        layout.addWidget(self.quick_replies)

        self.reply_row = QWidget(self.card)
        reply_layout = QHBoxLayout(self.reply_row)
        reply_layout.setContentsMargins(0, 0, 0, 0)
        reply_layout.setSpacing(5)
        self.reply_input = QLineEdit(self.reply_row)
        self.reply_input.setObjectName("bubbleReplyInput")
        self.reply_input.setPlaceholderText(tr("说一句…"))
        self.reply_input.setFixedHeight(26)
        self.reply_input.installEventFilter(self)
        self.reply_input.returnPressed.connect(self._submit_input)
        self.send_reply_btn = QPushButton(tr("发"), self.reply_row)
        self.send_reply_btn.setObjectName("bubbleReplySend")
        self.send_reply_btn.setFixedSize(28, 26)
        self.send_reply_btn.clicked.connect(self._submit_input)
        reply_layout.addWidget(self.reply_input, 1)
        reply_layout.addWidget(self.send_reply_btn)
        self.reply_row.setVisible(False)
        layout.addWidget(self.reply_row)

        self.footer_divider = QFrame(self.card)
        self.footer_divider.setObjectName("bubbleDivider")
        self.footer_divider.setFixedHeight(1)
        layout.addWidget(self.footer_divider)

        self.footer = QWidget(self.card)
        foot_layout = QHBoxLayout(self.footer)
        foot_layout.setContentsMargins(0, 0, 0, 0)
        foot_layout.setSpacing(6)
        self.reply_btn = QPushButton(tr("接着聊 →"), self.footer)
        self.reply_btn.setObjectName("bubblePrimary")
        self.reply_btn.setFixedHeight(26)
        self.reply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reply_btn.clicked.connect(self._on_reply)
        self.snooze_btn = QPushButton(tr("静音 1h"), self.footer)
        self.snooze_btn.setObjectName("bubbleGhost")
        self.snooze_btn.setFixedHeight(26)
        self.snooze_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.snooze_btn.setToolTip(tr("接下来 1 小时暂停自动看屏互动"))
        self.snooze_btn.clicked.connect(self._on_snooze)
        foot_layout.addWidget(self.reply_btn)
        foot_layout.addStretch(1)
        foot_layout.addWidget(self.snooze_btn)
        layout.addWidget(self.footer)

        outer.addWidget(self.card)
        self._bind_theme_signals()

    def _set_card_margins(self, direction: str):
        tail = self._TAIL_HEIGHT
        left = 15 + (tail if direction == "left" else 0)
        right = 15 + (tail if direction == "right" else 0)
        bottom = 12 + (tail if direction == "bottom" else 0)
        self._card_layout.setContentsMargins(left, 12, right, bottom)
        self.card.set_tail(direction, self.card.tail_anchor)

    def _bind_theme_signals(self):
        prefs = getattr(getattr(self.owner, "conversation_window", None), "preferences", None)
        if prefs is None or prefs is self._theme_source:
            return
        self._theme_source = prefs
        prefs.themeChanged.connect(lambda *_: self.refresh_theme())
        prefs.paletteChanged.connect(lambda *_: self.refresh_theme())

    def _apply_window_flags(self, on_top: bool, accepts_focus: bool = False):
        if sys.platform == "darwin":
            # A borderless window (without Qt.Tool) can still become key and take
            # keystrokes; only the non-focusable state opts out of focus.
            flags = Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
            if not accepts_focus:
                flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        else:
            flags = (
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
            )
            if not accepts_focus:
                flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        if on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if flags != self.windowFlags():
            was_visible = self.isVisible()
            self.setWindowFlags(flags)
            if was_visible:
                self.show()
        if sys.platform == "darwin":
            _configure_darwin_window(self, non_activating=not accepts_focus)

    def showEvent(self, event):
        super().showEvent(event)
        if sys.platform == "darwin":
            _configure_darwin_window(self, non_activating=not self._editing)

    def set_always_on_top(self, on_top: bool):
        self._apply_window_flags(on_top)

    def apply_theme(self, theme: str, accent: str = ""):
        t = resolve_menu_theme(theme, accent=accent)
        self._bind_theme_signals()
        self.shadow.setColor(QColor(4, 10, 18, 105) if theme != "light" else QColor(18, 28, 24, 38))
        self.card.set_theme(theme, t["accent"])
        self.dot.setPixmap(_rounded_avatar_pixmap(20, t["ring"]))
        self.setStyleSheet(f"""
            #speechBubbleCard {{ background: transparent; border: none; font-family: "Microsoft YaHei UI", "Segoe UI Variable Text", "Segoe UI", sans-serif; }}
            #bubbleAvatar {{ background: transparent; }}
            #bubbleTitle {{ color: {t["ink"]}; font-size: 12.5px; font-weight: 600; }}
            #bubbleTopic {{ color: {t["ink_secondary"]}; background: {_rgba(t["accent"], 0.07 if theme != "light" else 0.06)}; border: 1px solid {_rgba(t["accent"], 0.20 if theme != "light" else 0.16)}; border-radius: 9px; padding: 2px 8px; font-size: 10.5px; }}
            #bubbleClose {{ color: {t["muted"]}; background: transparent; border: none; border-radius: 11px; font-size: 15px; padding: 0; }}
            #bubbleClose:hover {{ color: {t["ink"]}; background: {t["hover"]}; }}
            #bubbleBody {{ color: {t["ink"]}; font-size: 13.5px; }}
            #bubbleDivider {{ background: {t["divider"]}; border: none; }}
            #bubblePrimary {{ background: {t["primary_bg"]}; color: {t["accent"]}; border: 1px solid {t["active_border"]}; border-radius: 13px; padding: 0 12px; font-size: 11px; font-weight: 600; }}
            #bubblePrimary:hover {{ background: {t["primary_hover"]}; }}
            #bubbleGhost {{ background: transparent; color: {t["muted"]}; border: 1px solid transparent; border-radius: 13px; padding: 0 10px; font-size: 11px; }}
            #bubbleGhost:hover {{ color: {t["ink"]}; background: {t["hover"]}; border-color: {t["active_border"]}; }}
            #bubbleReplyInput {{ color: {t["ink"]}; background: {_rgba(t["accent"], 0.06)}; border: 1px solid {t["active_border"]}; border-radius: 12px; padding: 0 9px; font-size: 11px; }}
            #bubbleReplySend {{ color: {t["accent"]}; background: {t["primary_bg"]}; border: 1px solid {t["active_border"]}; border-radius: 12px; font-size: 11px; font-weight: 600; }}
            #bubbleQuickReply {{ color: {t["ink_secondary"]}; background: {_rgba(t["accent"], 0.07)}; border: 1px solid {_rgba(t["accent"], 0.22)}; border-radius: 11px; padding: 3px 7px; font-size: 10.5px; }}
            #bubbleQuickReply:hover {{ color: {t["ink"]}; background: {t["hover"]}; }}
        """)
        self.card.update()

    def refresh_theme(self):
        self.apply_theme(self.owner.current_theme(), accent=self.owner.current_accent())

    def _message_width(self, message: str) -> int:
        font = self.body.font()
        font.setPixelSize(14)
        metrics = QFontMetrics(font)
        longest = max((metrics.horizontalAdvance(line) for line in message.splitlines() or [""]), default=0)
        return max(216, min(292, longest + 48))

    def _set_topic(self, topic: str, width: int):
        clean_topic = topic.strip()
        if not clean_topic:
            self.topic_label.clear()
            self.topic_label.setVisible(False)
            return
        metrics = QFontMetrics(self.topic_label.font())
        available = max(42, width - 94)
        self.topic_label.setText(metrics.elidedText(clean_topic, Qt.TextElideMode.ElideRight, available))
        self.topic_label.setVisible(True)

    def show_message(self, message: str, *, topic: str = "", interactive: bool = True,
                     duration_ms: int = 10000, quick_replies: list[str] | None = None,
                     user_echo: str = ""):
        was_visible = self.isVisible()
        if self._fade_animation is not None:
            self._fade_animation.stop()
        self._message = message
        self._topic = topic
        self._interactive = interactive
        self._duration_ms = max(2000, int(duration_ms))
        self._set_engaged(interactive)
        self._quick_replies = list(dict.fromkeys(
            item.strip()[:16] for item in (quick_replies or []) if isinstance(item, str) and item.strip()
        ))[:3]
        self._waiting = False
        self.refresh_theme()
        safe_message = html.escape(message).replace("\n", "<br/>")
        echo = tr("<div style=\"color: #92a29f; font-size: 11px;\">你：{value1}</div>", value1=html.escape(user_echo)) if user_echo else ""
        self.body.setText(echo + f'<div style="line-height: 138%;">{safe_message}</div>')
        width = self._message_width(message)
        self._set_topic(topic, width)
        self.footer.setVisible(interactive)
        self.footer_divider.setVisible(interactive)
        self.reply_row.setVisible(interactive)
        self.card.setMinimumWidth(width)
        self.card.setMaximumWidth(width)
        self.setFixedWidth(width + self._OUTER_MARGINS[0] + self._OUTER_MARGINS[2])
        self._render_quick_replies(width)
        self._fit_height()
        self.reposition()
        if was_visible:
            self.setWindowOpacity(1.0)
            self.show()
        else:
            self.setWindowOpacity(0.0)
            self.show()
            self._fade_animation = QPropertyAnimation(self, b"windowOpacity", self)
            self._fade_animation.setDuration(160)
            self._fade_animation.setStartValue(0.0)
            self._fade_animation.setEndValue(1.0)
            self._fade_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._fade_animation.start()
        if interactive:
            self._dismiss_timer.start(self._duration_ms)
        else:
            self._dismiss_timer.start(self._duration_ms)

    def _render_quick_replies(self, card_width: int | None = None):
        while self.quick_reply_layout.count():
            item = self.quick_reply_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
                widget.deleteLater()
        self.quick_replies.setVisible(bool(self._interactive and self._quick_replies))
        target_width = card_width if card_width is not None else self.card.width()
        margins = self._card_layout.contentsMargins()
        horizontal_padding = max(32, margins.left() + margins.right() + 2)
        content_width = max(160, target_width - horizontal_padding)
        rows: list[list[str]] = []
        metrics = QFontMetrics(self.reply_input.font())
        for index, text in enumerate(self._quick_replies):
            if (
                rows
                and len(rows[-1]) == 1
                and metrics.horizontalAdvance(rows[-1][0]) + metrics.horizontalAdvance(text) + 24
                <= content_width
            ):
                rows[-1].append(text)
            else:
                rows.append([text])
        for row, texts in enumerate(rows):
            cell_width = (
                (content_width - 5) // 2
                if len(texts) == 2 else content_width
            )
            column_span = 2 if len(texts) == 1 else 1
            for column, text in enumerate(texts):
                button = QPushButton(text, self.quick_replies)
                button.setObjectName("bubbleQuickReply")
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
                button.setMinimumWidth(0)
                button.setFixedWidth(cell_width)
                button.setMinimumHeight(25)
                button.setText(metrics.elidedText(text, Qt.TextElideMode.ElideRight, cell_width - 14))
                button.setToolTip(text)
                button.clicked.connect(lambda _checked=False, value=text: self._submit_reply(value))
                self.quick_reply_layout.addWidget(button, row, column, 1, column_span)

    def _begin_editing(self, *, activate: bool = True):
        if not self._editing:
            self._editing = True
            self._apply_window_flags(self.owner.always_on_top, accepts_focus=True)
        self._set_engaged(True)
        self._dismiss_timer.stop()
        self.show()
        if activate:
            self.activateWindow()
            self._focus_reply_input()

    def _focus_reply_input(self):
        if self.isVisible() and self._editing:
            self.activateWindow()
            self.reply_input.setFocus(Qt.FocusReason.MouseFocusReason)

    def _restore_non_activating(self):
        self._editing = False
        self._apply_window_flags(self.owner.always_on_top, accepts_focus=False)
        self._set_engaged(self._hovered or self._waiting)
        if self.isVisible() and not self._waiting and not self._hovered:
            self._dismiss_timer.start(self._duration_ms)

    def _submit_input(self):
        self._submit_reply(self.reply_input.text())
        self.reply_input.clear()

    def _submit_reply(self, text: str):
        text = " ".join(str(text or "").split()).strip()
        if not text or self._waiting or not self._interactive:
            return
        self._waiting = True
        self._pending_user_text = text
        self._dismiss_timer.stop()
        self._quick_replies = []
        self.quick_replies.setVisible(False)
        self.body.setText(tr("<div style=\"color: #92a29f; font-size: 11px;\">你：{value1}</div><div style=\"line-height: 138%;\">流萤正在想……</div>", value1=html.escape(text)))
        self._set_engaged(True)
        self._fit_height()
        self.reposition()
        self.quick_reply_submitted.emit(text)

    def set_waiting_status(self, status: str):
        if not self._waiting or not status:
            return
        echo = (
            tr("<div style=\"color: #92a29f; font-size: 11px;\">你：{value1}</div>", value1=html.escape(self._pending_user_text))
            if self._pending_user_text else ""
        )
        self.body.setText(echo + tr("<div style=\"line-height: 138%;\">流萤{value1}</div>", value1=html.escape(status)))
        self._fit_height()
        self.reposition()

    def set_waiting(self, waiting: bool):
        self._waiting = bool(waiting)
        self.reply_input.setEnabled(not self._waiting)
        self.send_reply_btn.setEnabled(not self._waiting)
        if self._waiting:
            self._dismiss_timer.stop()
            self._quick_replies = []
            self.quick_replies.setVisible(False)
            self._set_engaged(True)
            self._fit_height()
            self.reposition()

    def update_reply(self, message: str, *, mood: str = "", quick_replies: list[str] | None = None,
                     user_echo: str = ""):
        self._message = message
        self._waiting = False
        self._quick_replies = list(quick_replies or [])[:3]
        echo = tr("<div style=\"color: #92a29f; font-size: 11px;\">你：{value1}</div>", value1=html.escape(user_echo)) if user_echo else ""
        self.body.setText(echo + f'<div style="line-height: 138%;">{html.escape(message).replace(chr(10), "<br/>")}</div>')
        self.reply_input.setEnabled(True)
        self.send_reply_btn.setEnabled(True)
        if mood and hasattr(self.owner, "set_mood"):
            self.owner.set_mood(mood)
        width = self._message_width(message)
        self._set_topic(self._topic, width)
        self.card.setMinimumWidth(width)
        self.card.setMaximumWidth(width)
        self.setFixedWidth(width + self._OUTER_MARGINS[0] + self._OUTER_MARGINS[2])
        self._render_quick_replies(width)
        self._restore_non_activating()
        self._fit_height()
        self.reposition()

    def set_status(self, status: str, user_echo: str = ""):
        if not self._message:
            return
        echo = tr("<div style=\"color: #92a29f; font-size: 11px;\">你：{value1}</div>", value1=html.escape(user_echo)) if user_echo else ""
        self.body.setText(
            echo + f'<div style="line-height: 138%;">{html.escape(self._message).replace(chr(10), "<br/>")}</div>'
            f'<div style="color: #92a29f; font-size: 10px; margin-top: 4px;">{html.escape(status)}</div>'
        )
        self.reply_input.setEnabled(True)
        self.send_reply_btn.setEnabled(True)
        self._waiting = False
        self._set_engaged(True)
        self._fit_height()
        self.reposition()

    def _fit_height(self):
        card_width = self.card.maximumWidth()
        if card_width <= 0 or card_width > 10000:
            card_width = max(216, self.card.width())
        margins = self._card_layout.contentsMargins()
        body_width = max(120, card_width - margins.left() - margins.right())
        # Reset prior height bounds before measuring; QLabel.heightForWidth() clamps to minimumHeight().
        self.body.setMinimumHeight(0)
        self.body.setMaximumHeight(16777215)
        self.body.ensurePolished()
        self.body.setFixedWidth(body_width)
        self.body.updateGeometry()
        body_height = self.body.heightForWidth(body_width)
        if body_height > 0:
            self.body.setMinimumHeight(body_height)
            self.body.setMaximumHeight(body_height)
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self._card_layout.invalidate()
        self._card_layout.activate()
        outer_layout = self.layout()
        if outer_layout is not None:
            outer_layout.invalidate()
            outer_layout.activate()
            total_w = card_width + self._OUTER_MARGINS[0] + self._OUTER_MARGINS[2]
            total_h = outer_layout.heightForWidth(total_w)
            if total_h <= 0:
                total_h = outer_layout.sizeHint().height()
            if total_h > 0:
                self.setFixedSize(total_w, total_h)
                return
        self.adjustSize()

    def _set_engaged(self, engaged: bool):
        engaged = bool(engaged)
        if engaged == self._engaged:
            return
        self._engaged = engaged
        self.engaged_changed.emit(engaged)
        companion = getattr(self.owner, "screen_companion", None)
        if companion is not None:
            companion.bubble_engaged = engaged

    def reposition(self):
        if not self.owner:
            return
        self._bind_theme_signals()
        owner_geo = self.owner.frameGeometry()
        screen = QApplication.screenAt(owner_geo.center()) or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        w, h = self.width(), self.height()
        outer_left, outer_top, outer_right, outer_bottom = self._OUTER_MARGINS
        head_ratio = 0.54 if getattr(self.owner, "mirrored", False) else 0.46
        head_x = owner_geo.left() + int(owner_geo.width() * head_ratio)
        head_y = owner_geo.top() + int(owner_geo.height() * 0.24)
        x = owner_geo.center().x() - w // 2
        y = owner_geo.top() - h + outer_bottom + min(24, int(owner_geo.height() * 0.09))
        direction = "bottom"
        if y < geo.top() + 4:
            left_x = owner_geo.left() - w + outer_right + 8
            if left_x >= geo.left() + 4:
                direction = "right"
                x = left_x
            else:
                direction = "left"
                x = owner_geo.right() - outer_left - 8
            y = head_y - int(h * 0.32)
        prev_direction = self.card.tail_direction
        if direction != prev_direction:
            self._set_card_margins(direction)
            if self._interactive and self._quick_replies:
                self._render_quick_replies(self.card.maximumWidth())
            self._fit_height()
            w, h = self.width(), self.height()
            if direction == "bottom":
                x = owner_geo.center().x() - w // 2
            elif direction == "right":
                x = owner_geo.left() - w + outer_right + 8
            else:
                x = owner_geo.right() - outer_left - 8
            y = head_y - int(h * 0.32) if direction != "bottom" else (
                owner_geo.top() - h + outer_bottom + min(24, int(owner_geo.height() * 0.09))
            )
        if direction == "bottom":
            x = owner_geo.center().x() - w // 2
        x = max(geo.left() - outer_left + 4, min(x, geo.right() - w + outer_right - 4))
        y = max(geo.top() - outer_top + 4, min(y, geo.bottom() - h + outer_bottom - 4))
        if direction == "bottom":
            self.card.set_tail(direction, head_x - (x + outer_left))
        else:
            self.card.set_tail(direction, head_y - (y + outer_top))
        target = QPoint(x, y)
        if self.pos() != target:
            self.move(target)

    def enterEvent(self, event):
        self._hovered = True
        self._set_engaged(True)
        self._dismiss_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        if (
            self.isVisible() and not self._waiting
            and not self._editing and not self.reply_input.hasFocus()
        ):
            self._set_engaged(False)
            self._dismiss_timer.start(self._duration_ms)
        super().leaveEvent(event)

    def _on_reply(self):
        msg, topic = self._message, self._topic
        self.hide()
        self.reply_requested.emit(msg, topic)

    def _on_snooze(self):
        self.hide()
        self.snooze_requested.emit(60)

    def eventFilter(self, watched, event):
        if watched is self.reply_input and event.type() == QEvent.Type.MouseButtonPress:
            self._begin_editing()
            self._focus_reply_input()
        if watched is self.reply_input and event.type() == QEvent.Type.FocusIn:
            self._begin_editing(activate=False)
        if watched is self.reply_input and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.reply_input.clear()
                self._restore_non_activating()
                self.clearFocus()
                return True
        return super().eventFilter(watched, event)

    def closeEvent(self, event):
        self._dismiss_timer.stop()
        if self._fade_animation is not None:
            self._fade_animation.stop()
        self._set_engaged(False)
        super().closeEvent(event)

    def hideEvent(self, event):
        self._hovered = False
        self._set_engaged(False)
        self._restore_non_activating()
        if not self._waiting:
            companion = getattr(self.owner, "screen_companion", None)
            session = getattr(companion, "session", None)
            if session is not None and getattr(session, "jpeg_bytes", b""):
                session.jpeg_bytes = b""
        super().hideEvent(event)


class Live2DPage(QWebEnginePage):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings().setAttribute(
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False,
        )

    def javaScriptConsoleMessage(self, level, message, line, source):
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            print(f"Live2D JavaScript: {message} ({source}:{line})", flush=True)


class Live2DWindow(QWidget):
    conversation_requested = Signal()

    _WM_ENTERSIZEMOVE = 0x0231
    _WM_EXITSIZEMOVE = 0x0232
    _FOCUS_THROTTLE_MS = 33
    _DRAG_MOVE_COALESCE_MS = 8
    _BUBBLE_REPOSITION_MS = 16
    _SYSTEM_MOVE_GUARD_MS = 120

    def __init__(self, url: str, *, check: bool = False, screenshot: Path | None = None, data_root: Path = DATA_ROOT):
        super().__init__()
        self.check = check
        self.screenshot = screenshot
        self.ready = False
        self.verifying = False
        self.press_position = None
        self.window_position = None
        self.dragged = False
        self.pending_tap = None
        self.tap_timer = QTimer(self)
        self.tap_timer.setSingleShot(True)
        self.tap_timer.timeout.connect(self._fire_pending_tap)
        self._position_save_timer = QTimer(self)
        self._position_save_timer.setSingleShot(True)
        self._position_save_timer.setInterval(150)
        self._position_save_timer.timeout.connect(self._persist_position)
        self._focus_timer = QTimer(self)
        self._focus_timer.setSingleShot(True)
        self._focus_timer.setInterval(self._FOCUS_THROTTLE_MS)
        self._focus_timer.timeout.connect(self._flush_pending_focus)
        self._pending_focus: tuple[float, float] | None = None
        self._last_focus_at = 0.0
        self._drag_move_timer = QTimer(self)
        self._drag_move_timer.setSingleShot(True)
        self._drag_move_timer.setInterval(self._DRAG_MOVE_COALESCE_MS)
        self._drag_move_timer.timeout.connect(self._flush_pending_drag_move)
        self._pending_drag_pos: QPoint | None = None
        self._last_drag_move_at = 0.0
        self._bubble_reposition_timer = QTimer(self)
        self._bubble_reposition_timer.setSingleShot(True)
        self._bubble_reposition_timer.setInterval(self._BUBBLE_REPOSITION_MS)
        self._bubble_reposition_timer.timeout.connect(self._flush_bubble_reposition)
        self._last_bubble_reposition_at = 0.0
        self._system_move_active = False
        self._system_move_pending = False
        self._system_move_guard_timer = QTimer(self)
        self._system_move_guard_timer.setSingleShot(True)
        self._system_move_guard_timer.setInterval(self._SYSTEM_MOVE_GUARD_MS)
        self._system_move_guard_timer.timeout.connect(self._clear_system_move_pending)
        self._drag_optimizing = False
        self._mood_sync_generation = 0
        self.state = {}
        self.current_mood = "idle"
        self._mood_reset_timer = QTimer(self)
        self._mood_reset_timer.setSingleShot(True)
        self._mood_reset_timer.timeout.connect(self._reset_temporary_mood)
        self.data_root = data_root
        self.conversation_window = None
        self.desktop_menu = None
        self.speech_bubble: FireflySpeechBubble | None = None
        self.screen_companion: ScreenCompanionController | None = None
        self.companion_bubble_duration_ms = 11000
        self.restart_requested = False
        self.settings = QSettings(str(data_root / "desktop.ini"), QSettings.Format.IniFormat)
        self.always_on_top = True if check else self.settings.value("always_on_top", True, type=bool)
        saved_mirror_mode = str(self.settings.value("mirror_mode", "auto") or "auto").strip()
        self.mirror_mode = "normal" if check else (
            saved_mirror_mode if saved_mirror_mode in {"auto", "normal", "mirrored"} else "auto"
        )
        self.mirrored = False
        if sys.platform == "darwin":
            flags = _darwin_pet_flags(always_on_top=self.always_on_top)
        else:
            flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
            if self.always_on_top:
                flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.retranslate()
        width = 430 if check else int(self.settings.value("width", 430))
        self.resize(max(240, min(900, width)), round(max(240, min(900, width)) * 0.7))
        screen = QApplication.primaryScreen().availableGeometry()
        default_position = QPoint(screen.right() - self.width() - 35, screen.bottom() - self.height() - 35)
        position = default_position if check else self.settings.value("position", default_position)
        self.move(position if isinstance(position, QPoint) else default_position)
        if not any(s.availableGeometry().intersects(self.geometry()) for s in QApplication.screens()):
            self.move(default_position)
        self.mirrored = self._should_mirror_for_screen(use_hysteresis=False)
        if sys.platform == "darwin":
            _clamp_to_available_screen(self)

        self.view = QWebEngineView(self)
        self.view.setStyleSheet("background: transparent;")
        self.view.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.view.setAutoFillBackground(False)
        page = Live2DPage(self.view)
        page.setBackgroundColor(QColor(0, 0, 0, 0))
        self.view.setPage(page)
        page.renderProcessTerminated.connect(lambda *_: self.failed(tr("WebEngine 渲染进程退出")))
        self.view.loadFinished.connect(self.loaded)
        self.view.setGeometry(self.rect())
        self.poll = QTimer(self)
        self.poll.setInterval(250)
        self.poll.timeout.connect(self.read_state)
        self.deadline = QTimer(self)
        self.deadline.setSingleShot(True)
        self.deadline.timeout.connect(lambda: self.failed(tr("Live2D 加载超过 60 秒")))
        self.deadline.start(60000)
        self.view.load(QUrl(url))
        if not check:
            self.screen_companion = ScreenCompanionController(
                self,
                screen_provider=self._companion_screen,
                model_factory=self._companion_model,
                on_usage=self._record_companion_usage,
                on_metrics=self._record_companion_metrics,
                data_root=self.data_root,
            )
            self.screen_companion.memoryUpdated.connect(self._on_companion_memory_updated)
            self.screen_companion.interactionReady.connect(self._on_companion_interaction)
            self.screen_companion.loadingRequested.connect(self._on_companion_loading)
            self.screen_companion.notice.connect(self._on_companion_notice)
            self.screen_companion.bubbleReplyReady.connect(self._on_bubble_reply_ready)
            self.screen_companion.bubbleReplyStarted.connect(self._on_bubble_reply_started)
            self.screen_companion.bubbleReplyStatus.connect(self._on_bubble_reply_status)
            self.screen_companion.bubbleReplyFailed.connect(self._on_bubble_reply_failed)

    def retranslate(self) -> None:
        """Re-apply the active language to the desktop pet's native chrome."""
        self.setWindowTitle(tr("FireFlyCCW · 流萤"))
        self.setToolTip(tr("单击互动 · 双击对话 · 左键拖动 · 滚轮缩放 · 右键菜单"))

    def _on_companion_memory_updated(self, _kind: str):
        conv = self.conversation_window
        bridge = getattr(conv, "bridge", None) if conv is not None else None
        signal = getattr(bridge, "memoryUpdated", None)
        if signal is not None:
            try:
                signal.emit("chat")
            except RuntimeError:
                pass

    def loaded(self, success: bool):
        if success:
            self.poll.start()
        else:
            self.failed(tr("Live2D 页面加载失败"))

    def failed(self, message: str):
        self.poll.stop()
        self.deadline.stop()
        print(message, flush=True)
        self.setToolTip(message)
        if self.check:
            QApplication.instance().exit(1)

    def command(self, method: str, *args):
        if self.ready:
            arguments = ", ".join(json.dumps(value, ensure_ascii=True) for value in args)
            self.view.page().runJavaScript(f"window.fireAgentLive2D.{method}({arguments})")

    def _fire_pending_tap(self):
        if self.pending_tap is None:
            return
        x, y = self.pending_tap
        self.pending_tap = None
        self.tap(x, y)

    def tap(self, x: float, y: float):
        if not self.ready:
            return
        arguments = ", ".join(json.dumps(value, ensure_ascii=True) for value in (x, y))
        self.view.page().runJavaScript(
            f"window.fireAgentLive2D.tap({arguments})",
            self._accept_tap,
        )

    def _schedule_mood_reset(self, mood: str):
        if mood in PERSISTENT_MOODS:
            self._mood_reset_timer.stop()
        else:
            self._mood_reset_timer.start(ACTION_RESET_MS.get(mood, DEFAULT_MOOD_RESET_MS))

    def _reset_temporary_mood(self):
        if self.current_mood in PERSISTENT_MOODS:
            return
        self._mood_sync_generation = getattr(self, "_mood_sync_generation", 0) + 1
        self.current_mood = "idle"
        if self.desktop_menu is not None:
            try:
                self.desktop_menu.sync_mood("idle")
            except RuntimeError:
                pass
        if self.ready:
            self.view.page().runJavaScript(
                'if (window.fireAgentLive2DState?.lastMood !== "idle") window.fireAgentLive2D?.setMood?.("idle");'
            )

    def _accept_tap(self, mood):
        if isinstance(mood, str) and mood:
            self._mood_sync_generation = getattr(self, "_mood_sync_generation", 0) + 1
            self.current_mood = mood
            self._schedule_mood_reset(mood)
            if self.desktop_menu is not None:
                try:
                    self.desktop_menu.sync_mood(mood)
                except RuntimeError:
                    pass

    def set_mood(self, mood: str):
        self._mood_sync_generation = getattr(self, "_mood_sync_generation", 0) + 1
        self.current_mood = mood
        self._schedule_mood_reset(mood)
        self.command("setMood", mood)
        if self.desktop_menu is not None:
            try:
                self.desktop_menu.sync_mood(mood)
            except RuntimeError:
                pass

    def set_lip_sync_level(self, level: float):
        self.command("setLipSyncLevel", level)

    def read_state(self):
        self.view.page().runJavaScript("JSON.stringify(window.fireAgentLive2DState || {})", self.accept_state)

    def accept_state(self, raw):
        if not isinstance(raw, str):
            return
        try:
            state = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            logger.debug("Ignoring invalid Live2D state JSON")
            return
        if not isinstance(state, dict):
            logger.debug("Ignoring non-object Live2D state")
            return
        self.state = state
        if self.state.get("error"):
            self.failed(self.state["error"])
            return
        if not self.state.get("ready") or self.state.get("frames", 0) < 3:
            return
        if not self.ready:
            self.ready = True
            self._update_auto_mirror(force_sync=True, use_hysteresis=False)
            print(f"Live2D ready: {self.state.get('modelName')}", flush=True)
        if self.check:
            if not self.verifying:
                self.verifying = True
                self.command("setMood", "happy")
                self.command("focus", self.width() / 2, self.height() / 2)
                self.set_lip_sync_level(0.65)
                QTimer.singleShot(1800, self.finish_check)
        else:
            self.poll.stop()
            self.deadline.stop()

    def finish_check(self):
        self.poll.stop()
        self.deadline.stop()
        passed = (
            self.state.get("webgl") and self.state.get("frames", 0) > 5
            and self.state.get("expressionApplied") and self.state.get("lastMood") == "happy"
            and self.state.get("mouth", 0) > 0.4 and self.state.get("lastFocus")
            and not self.state.get("error")
        )
        if passed and self.screenshot:
            self.screenshot.parent.mkdir(parents=True, exist_ok=True)
            passed = self.view.grab().save(str(self.screenshot))
        print(json.dumps(self.state, ensure_ascii=True), flush=True)
        print("PASS: Live2D WebGL / expression / focus / lip sync" if passed else "FAIL: Live2D render check", flush=True)
        QApplication.instance().exit(0 if passed else 1)

    def showEvent(self, event):
        super().showEvent(event)
        if sys.platform == "darwin":
            _configure_darwin_window(self, non_activating=True)

    def resizeEvent(self, event):
        if hasattr(self, "view"):
            self.view.setGeometry(self.rect())
        update_mirror = getattr(self, "_update_auto_mirror", None)
        if update_mirror is not None:
            update_mirror()
        self._schedule_bubble_reposition(immediate=True)
        super().resizeEvent(event)

    def moveEvent(self, event):
        update_mirror = getattr(self, "_update_auto_mirror", None)
        if update_mirror is not None:
            update_mirror()
        self._schedule_bubble_reposition(immediate=False)
        if not self.check and self.isVisible():
            self._position_save_timer.start()
        super().moveEvent(event)

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32" and ctypes is not None and bytes(eventType) == b"windows_generic_MSG":
            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
            except (TypeError, ValueError, OSError):
                msg = None
            if msg is not None:
                if msg.message == self._WM_ENTERSIZEMOVE:
                    self._system_move_active = True
                    self._clear_system_move_pending()
                    self._begin_drag_optimization()
                elif msg.message == self._WM_EXITSIZEMOVE:
                    self._system_move_active = False
                    self._end_drag_optimization()
        return super().nativeEvent(eventType, message)

    def _is_drag_in_progress(self) -> bool:
        return bool(
            getattr(self, "dragged", False)
            or getattr(self, "_system_move_active", False)
            or getattr(self, "_system_move_pending", False)
            or getattr(self, "_drag_optimizing", False)
        )

    def _cancel_pending_focus(self):
        self._pending_focus = None
        timer = getattr(self, "_focus_timer", None)
        if timer is not None:
            timer.stop()

    def _schedule_focus(self, x: float, y: float):
        if not getattr(self, "ready", False) or self._is_drag_in_progress():
            return
        now = time.monotonic()
        elapsed_ms = (now - getattr(self, "_last_focus_at", 0.0)) * 1000.0
        timer = getattr(self, "_focus_timer", None)
        if timer is None or (not timer.isActive() and elapsed_ms >= self._FOCUS_THROTTLE_MS):
            self._pending_focus = None
            self._last_focus_at = now
            self.command("focus", x, y)
            return
        self._pending_focus = (x, y)
        if not timer.isActive():
            remaining = max(1, int(round(self._FOCUS_THROTTLE_MS - elapsed_ms)))
            timer.start(remaining)

    def _flush_pending_focus(self):
        coords = getattr(self, "_pending_focus", None)
        self._pending_focus = None
        if coords is None or not getattr(self, "ready", False) or self._is_drag_in_progress():
            return
        self._last_focus_at = time.monotonic()
        self.command("focus", coords[0], coords[1])

    def _clear_system_move_pending(self):
        self._system_move_pending = False
        timer = getattr(self, "_system_move_guard_timer", None)
        if timer is not None:
            timer.stop()

    def _begin_drag_optimization(self):
        self._cancel_pending_focus()
        if getattr(self, "_drag_optimizing", False):
            return
        self._drag_optimizing = True
        view = getattr(self, "view", None)
        if view is not None:
            view.setUpdatesEnabled(False)
        if getattr(self, "ready", False):
            self.command("setPaused", True)

    def _end_drag_optimization(self):
        self._clear_system_move_pending()
        was_optimizing = getattr(self, "_drag_optimizing", False)
        self._drag_optimizing = False
        if not was_optimizing:
            return
        view = getattr(self, "view", None)
        if view is not None:
            view.setUpdatesEnabled(True)
            view.update()
        if getattr(self, "ready", False):
            self.command("setPaused", False)
        update_mirror = getattr(self, "_update_auto_mirror", None)
        if update_mirror is not None:
            update_mirror()
        self._schedule_bubble_reposition(immediate=True)
        if not getattr(self, "check", False) and self.isVisible():
            timer = getattr(self, "_position_save_timer", None)
            if timer is not None:
                timer.start()

    def _schedule_drag_move(self, target: QPoint):
        now = time.monotonic()
        elapsed_ms = (now - getattr(self, "_last_drag_move_at", 0.0)) * 1000.0
        timer = getattr(self, "_drag_move_timer", None)
        if timer is None or (not timer.isActive() and elapsed_ms >= self._DRAG_MOVE_COALESCE_MS):
            self._pending_drag_pos = None
            self._last_drag_move_at = now
            self.move(target)
            return
        self._pending_drag_pos = target
        if not timer.isActive():
            remaining = max(1, int(round(self._DRAG_MOVE_COALESCE_MS - elapsed_ms)))
            timer.start(remaining)

    def _flush_pending_drag_move(self):
        timer = getattr(self, "_drag_move_timer", None)
        if timer is not None:
            timer.stop()
        target = getattr(self, "_pending_drag_pos", None)
        self._pending_drag_pos = None
        if target is None:
            return
        self._last_drag_move_at = time.monotonic()
        self.move(target)

    def _schedule_bubble_reposition(self, *, immediate: bool = False):
        bubble = getattr(self, "speech_bubble", None)
        timer = getattr(self, "_bubble_reposition_timer", None)
        if bubble is None or not bubble.isVisible():
            if timer is not None:
                timer.stop()
            return
        now = time.monotonic()
        elapsed_ms = (now - getattr(self, "_last_bubble_reposition_at", 0.0)) * 1000.0
        if immediate or timer is None or (not timer.isActive() and elapsed_ms >= self._BUBBLE_REPOSITION_MS):
            if timer is not None:
                timer.stop()
            self._last_bubble_reposition_at = now
            bubble.reposition()
            return
        if not timer.isActive():
            remaining = max(1, int(round(self._BUBBLE_REPOSITION_MS - elapsed_ms)))
            timer.start(remaining)

    def _flush_bubble_reposition(self):
        bubble = getattr(self, "speech_bubble", None)
        if bubble is None or not bubble.isVisible():
            return
        self._last_bubble_reposition_at = time.monotonic()
        bubble.reposition()

    def _clear_drag_state(self):
        self.tap_timer.stop()
        drag_timer = getattr(self, "_drag_move_timer", None)
        if drag_timer is not None:
            drag_timer.stop()
        self._pending_drag_pos = None
        cancel_focus = getattr(self, "_cancel_pending_focus", None)
        if cancel_focus is not None:
            cancel_focus()
        self.press_position = None
        self.window_position = None
        self.dragged = False
        self.pending_tap = None

    def _start_system_move(self) -> bool:
        handle = self.windowHandle()
        if handle is None or not hasattr(handle, "startSystemMove"):
            return False
        try:
            started = bool(handle.startSystemMove())
        except RuntimeError:
            started = False
        if started:
            self._clear_drag_state()
            self._system_move_pending = True
            guard_timer = getattr(self, "_system_move_guard_timer", None)
            if guard_timer is not None:
                guard_timer.start()
            self._position_save_timer.start()
        return started

    def _persist_position(self):
        if self.check:
            return
        self.settings.setValue("position", self.pos())
        self.settings.sync()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._cancel_pending_focus()
            if not getattr(self, "_system_move_active", False):
                self._end_drag_optimization()
            self.tap_timer.stop()
            self.pending_tap = None
            self.dragged = False
            self.press_position = event.globalPosition().toPoint()
            self.window_position = self.pos()
        elif event.button() == Qt.MouseButton.RightButton:
            self._cancel_pending_focus()
            self.tap_timer.stop()
            self.pending_tap = None
            self.show_menu(event.globalPosition().toPoint())

    def mouseMoveEvent(self, event):
        buttons = event.buttons()
        if self.press_position is not None and buttons & Qt.MouseButton.LeftButton:
            current = event.globalPosition().toPoint()
            delta = current - self.press_position
            if not self.dragged and delta.x() * delta.x() + delta.y() * delta.y() >= 36:
                self.dragged = True
                if self._start_system_move():
                    return
                begin_opt = getattr(self, "_begin_drag_optimization", None)
                if begin_opt is not None:
                    begin_opt()
            if self.dragged:
                target = self.window_position + delta
                schedule_move = getattr(self, "_schedule_drag_move", None)
                if schedule_move is not None:
                    schedule_move(target)
                else:
                    self.move(target)
        elif not (buttons & Qt.MouseButton.LeftButton):
            is_dragging = getattr(self, "_is_drag_in_progress", None)
            if is_dragging is not None and is_dragging():
                return
            schedule_focus = getattr(self, "_schedule_focus", None)
            if schedule_focus is not None:
                schedule_focus(event.position().x(), event.position().y())
            else:
                self.command("focus", event.position().x(), event.position().y())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if self.dragged:
                flush_move = getattr(self, "_flush_pending_drag_move", None)
                if flush_move is not None:
                    flush_move()
            if self.press_position is not None and not self.dragged:
                self.pending_tap = (event.position().x(), event.position().y())
                interval = max(220, min(280, QApplication.doubleClickInterval()))
                self.tap_timer.start(interval)
            self.press_position = None
            self.window_position = None
            self.dragged = False
            if not getattr(self, "_system_move_active", False):
                end_opt = getattr(self, "_end_drag_optimization", None)
                if end_opt is not None:
                    end_opt()
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._clear_drag_state()
            if not getattr(self, "_system_move_active", False):
                self._end_drag_optimization()
            self.conversation_requested.emit()
            event.accept()

    def leaveEvent(self, event):
        self._cancel_pending_focus()
        if not self._is_drag_in_progress():
            self.command("resetFocus")
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._system_move_active = False
        self._clear_drag_state()
        self._end_drag_optimization()
        super().hideEvent(event)

    def wheelEvent(self, event):
        self.scale(1.08 if event.angleDelta().y() > 0 else 1 / 1.08)

    def scale(self, factor: float):
        width = max(240, min(900, round(self.width() * factor)))
        self.set_width(width)

    def set_width(self, width: int):
        self.resize(width, round(width * 0.7))
        if not self.check:
            self.settings.setValue("width", width)
            self.settings.sync()

    def _should_mirror_for_screen(self, *, use_hysteresis: bool = True) -> bool:
        if getattr(self, "check", False):
            return False
        mode = getattr(self, "mirror_mode", "auto")
        if mode == "mirrored":
            return True
        if mode == "normal":
            return False
        app = QApplication.instance()
        if app is None:
            return bool(getattr(self, "mirrored", False))
        center = self.frameGeometry().center()
        screen = QApplication.screenAt(center) or QApplication.primaryScreen()
        if screen is None:
            return bool(getattr(self, "mirrored", False))
        geo = screen.availableGeometry()
        if geo.width() <= 0:
            return bool(getattr(self, "mirrored", False))
        midpoint = geo.left() + geo.width() / 2.0
        if not use_hysteresis:
            return center.x() >= midpoint
        hysteresis = min(40.0, max(16.0, geo.width() * 0.03))
        if getattr(self, "mirrored", False):
            return center.x() >= midpoint - hysteresis
        return center.x() >= midpoint + hysteresis

    def _update_auto_mirror(self, *, force_sync: bool = False, use_hysteresis: bool = True) -> bool:
        target = self._should_mirror_for_screen(use_hysteresis=use_hysteresis)
        changed = target != bool(getattr(self, "mirrored", False))
        self.mirrored = target
        if (changed or force_sync) and getattr(self, "ready", False):
            self.command("setMirrored", self.mirrored)
        if changed:
            self._schedule_bubble_reposition(immediate=True)
        return self.mirrored

    def set_mirror_mode(self, mode: str) -> str:
        target = str(mode or "auto").strip()
        if target not in {"auto", "normal", "mirrored"}:
            target = "auto"
        self.mirror_mode = target
        self._update_auto_mirror(use_hysteresis=False)
        if self.desktop_menu is not None:
            try:
                self.desktop_menu.sync_mirror_mode(self.mirror_mode)
            except RuntimeError:
                pass
        if not self.check:
            self.settings.setValue("mirror_mode", self.mirror_mode)
            self.settings.sync()
        return self.mirror_mode

    def set_always_on_top(self, enabled: bool):
        visible = self.isVisible()
        self.always_on_top = enabled
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if visible:
            self.show()
        if self.speech_bubble is not None:
            self.speech_bubble.set_always_on_top(enabled)
        self.settings.setValue("always_on_top", enabled)
        self.settings.sync()

    def _companion_screen(self):
        return QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()

    def _companion_model(self):
        conv = self.conversation_window
        if conv is not None and hasattr(conv, "settings"):
            settings = conv.settings.profiles.model_settings("companion")
            return make_screen_companion_model(settings=settings, timeout=120)
        return make_screen_companion_model(timeout=120)

    def _record_companion_usage(self, **kwargs):
        conv = self.conversation_window
        usage = getattr(conv, "usage", None) if conv is not None else None
        root = self.data_root
        usage_store = getattr(usage, "store", None)
        usage_path = getattr(usage_store, "path", None)
        if usage_path:
            root = Path(usage_path).parent
        TokenUsageStore(root).record_safe(
            mode="chat",
            source=kwargs.get("source", "desktop_companion"),
            model=kwargs.get("model", "") or tr("未知模型"),
            provider=kwargs.get("provider", ""),
            input_tokens=kwargs.get("input_tokens", 0),
            output_tokens=kwargs.get("output_tokens", 0),
            total_tokens=kwargs.get("total_tokens", 0),
            estimated=kwargs.get("estimated", False),
        )
        if usage is not None:
            try:
                notify = getattr(usage, "notify_from_worker", None)
                if callable(notify):
                    notify()
                else:
                    signal = getattr(usage, "updated", None)
                    if signal is not None:
                        signal.emit()
            except Exception:
                logger.warning("Failed to refresh Token usage view", exc_info=True)

    def _record_companion_metrics(self, metrics: dict):
        logger.info(
            "screen companion timing capture_ms=%.1f encode_ms=%.1f llm_ms=%.1f "
            "total_ms=%.1f jpeg_bytes=%d model=%s fallback_used=%s",
            float(metrics.get("capture_ms", 0)),
            float(metrics.get("encode_ms", 0)),
            float(metrics.get("llm_ms", 0)),
            float(metrics.get("total_ms", 0)),
            int(metrics.get("jpeg_bytes", 0)),
            str(metrics.get("model", ""))[:120],
            bool(metrics.get("fallback_used", False)),
        )

    def configure_screen_companion(self, prefs: dict):
        if not isinstance(prefs, dict):
            return
        try:
            bubble_duration = int(prefs.get("screen_companion_bubble_duration", 11))
        except (TypeError, ValueError):
            bubble_duration = 11
        self.companion_bubble_duration_ms = max(4000, min(60000, bubble_duration * 1000))
        if self.screen_companion is None:
            return
        self.screen_companion.configure(
            enabled=bool(prefs.get("screen_companion_enabled", False)),
            mode=str(prefs.get("screen_companion_mode", "smart")),
            interval_seconds=int(prefs.get("screen_companion_interval", 90)),
            random_interval=bool(prefs.get("screen_companion_random_interval", False)),
            interval_min=int(prefs.get("screen_companion_interval_min", 120)),
            interval_max=int(prefs.get("screen_companion_interval_max", 600)),
            style=str(prefs.get("screen_companion_style", "canon")),
            skip_fullscreen=bool(prefs.get("screen_companion_skip_fullscreen", True)),
            ignore_keywords=str(prefs.get("screen_companion_ignore", "")),
            memory_mode=str(prefs.get("screen_companion_memory_mode", "replies_and_habits")),
        )

    def is_screen_companion_active(self) -> bool:
        return bool(
            self.screen_companion is not None
            and self.screen_companion.enabled
            and self.screen_companion.mode != "manual"
            and not self.screen_companion.is_snoozed()
        )

    def trigger_screen_companion_now(self) -> bool:
        if self.screen_companion is None:
            return False
        if self.ready:
            self.set_mood("watch")
        return self.screen_companion.trigger_now()

    def toggle_screen_companion(self) -> bool:
        if self.screen_companion is None:
            return False
        next_enabled = not self.is_screen_companion_active()
        conv = self.conversation_window
        if conv is not None and hasattr(conv, "preferences"):
            if next_enabled and self.screen_companion.is_snoozed():
                self.screen_companion._snooze_until = 0.0
            conv.preferences.setScreenCompanion(json.dumps({
                "enabled": next_enabled,
                "mode": "smart" if (next_enabled and self.screen_companion.mode == "manual") else self.screen_companion.mode,
            }))
        else:
            self.screen_companion.configure(
                enabled=next_enabled,
                mode="smart" if (next_enabled and self.screen_companion.mode == "manual") else self.screen_companion.mode,
                interval_seconds=self.screen_companion.interval_seconds,
                random_interval=self.screen_companion.random_interval,
                interval_min=self.screen_companion.interval_min,
                interval_max=self.screen_companion.interval_max,
                style=self.screen_companion.style,
                skip_fullscreen=self.screen_companion.skip_fullscreen,
                ignore_keywords=self.screen_companion.ignore_keywords,
            )
        return self.is_screen_companion_active()

    def snooze_screen_companion(self, minutes: int = 60):
        if self.screen_companion is not None:
            self.screen_companion.snooze(minutes)
        self.show_speech_bubble(
            tr("好的，接下来 {minutes} 分钟我先安静待着，不打扰你啦。", minutes=minutes),
            mood="smile",
            interactive=False,
            duration_ms=3200,
        )

    def show_speech_bubble(self, message: str, *, mood: str = "", topic: str = "",
                           interactive: bool = True, duration_ms: int = 10000,
                           quick_replies: list[str] | None = None, user_echo: str = ""):
        if mood and self.ready:
            self.set_mood(mood)
        if self.speech_bubble is None:
            self.speech_bubble = FireflySpeechBubble(self)
            self.speech_bubble.reply_requested.connect(self._continue_in_chat)
            self.speech_bubble.quick_reply_submitted.connect(self._send_bubble_reply)
            self.speech_bubble.snooze_requested.connect(self.snooze_screen_companion)
        self.speech_bubble.show_message(
            message, topic=topic, interactive=interactive, duration_ms=duration_ms,
            quick_replies=quick_replies, user_echo=user_echo,
        )

    def _on_companion_interaction(self, message: str, mood: str, topic: str):
        quick_replies = (
            self.screen_companion.session.quick_replies
            if self.screen_companion is not None else []
        )
        self.show_speech_bubble(
            message, mood=mood, topic=topic, interactive=True,
            duration_ms=self.companion_bubble_duration_ms,
            quick_replies=quick_replies,
        )

    def _on_bubble_reply_ready(self, result: dict):
        if self.speech_bubble is not None and self.speech_bubble.isVisible():
            self.speech_bubble.update_reply(
                result.get("message", ""), mood=result.get("mood", ""),
                quick_replies=result.get("quick_replies") or [],
                user_echo=result.get("user_echo", ""),
            )

    def _send_bubble_reply(self, text: str):
        if self.screen_companion is None or not self.screen_companion.send_bubble_reply(text):
            if self.speech_bubble is not None:
                self.speech_bubble.set_waiting(False)
                self.speech_bubble.update_reply(tr("我还在整理刚才的话，你再等我一下，好吗？"))
        elif self.speech_bubble is not None:
            self.speech_bubble.set_waiting(True)

    def _on_bubble_reply_started(self, _text: str):
        if self.ready:
            self.set_mood("thinking")

    def _on_bubble_reply_status(self, status: str):
        if self.ready:
            self.set_mood("watch")
        if self.speech_bubble is not None and self.speech_bubble.isVisible():
            self.speech_bubble.set_waiting_status(status)

    def _on_bubble_reply_failed(self, message: str, user_text: str):
        if self.speech_bubble is not None:
            controller = self.screen_companion
            session_replies = getattr(getattr(controller, "session", None), "quick_replies", None)
            previous = getattr(controller, "_last_bubble_message", "") or self.speech_bubble._message
            quick_replies = (
                getattr(controller, "_last_bubble_quick_replies", None)
                or session_replies
                or self.speech_bubble._quick_replies
            )
            self.speech_bubble.update_reply(
                previous, mood="thinking", quick_replies=quick_replies, user_echo=user_text,
            )
            self.speech_bubble.reply_input.setText(user_text)
            self.speech_bubble.set_status(message, user_echo=user_text)

    def _on_companion_loading(self):
        self.show_speech_bubble(tr("我先瞄一眼屏幕…"), mood="watch", interactive=False, duration_ms=30000)

    def _on_companion_notice(self, message: str):
        self.show_speech_bubble(message, mood="thinking", interactive=False, duration_ms=4200)

    def _continue_in_chat(self, message: str, topic: str):
        conv = self.conversation_window
        if conv is not None and hasattr(conv, "bridge"):
            session = self.screen_companion.session if self.screen_companion is not None else None
            conv.bridge.continue_from_desktop_companion(
                message, topic,
                observation=getattr(session, "observation", ""),
                window_title=getattr(session, "window_title", ""),
                turns=getattr(session, "turns", None),
            )
            conv.reveal()
        else:
            self.conversation_requested.emit()

    def reset_position(self):
        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - self.width() - 35, screen.bottom() - self.height() - 35)
        self._update_auto_mirror(use_hysteresis=False)
        self.settings.setValue("position", self.pos())
        self.settings.sync()

    def current_theme(self) -> str:
        if self.conversation_window and hasattr(self.conversation_window, "preferences"):
            return self.conversation_window.preferences.current().get("theme", "dark")
        prefs = QSettings(str(self.data_root / "preferences.ini"), QSettings.Format.IniFormat)
        theme = prefs.value("theme", "dark")
        return theme if theme in {"dark", "light"} else "dark"

    def set_theme(self, theme: str) -> str:
        target = "light" if theme == "light" else "dark"
        conv = self.conversation_window
        if conv is not None and hasattr(conv, "preferences"):
            conv.preferences.setValue("theme", target)
        else:
            prefs = QSettings(str(self.data_root / "preferences.ini"), QSettings.Format.IniFormat)
            prefs.setValue("theme", target)
            prefs.sync()
            if self.speech_bubble is not None:
                self.speech_bubble.refresh_theme()
        return self.current_theme()

    def current_accent(self) -> str:
        if self.conversation_window and hasattr(self.conversation_window, "preferences"):
            prefs = self.conversation_window.preferences.current()
        else:
            settings = QSettings(str(self.data_root / "preferences.ini"), QSettings.Format.IniFormat)
            theme = self.current_theme()
            preset = settings.value("color_preset", "firefly")
            custom = settings.value("custom_accent", "")
            prefs = {"theme": theme, "color_preset": preset, "custom_accent": custom}
        if prefs.get("custom_accent"):
            return prefs["custom_accent"]
        preset = prefs.get("color_preset", "firefly")
        theme = prefs.get("theme", "dark")
        return COLOR_PRESETS.get(preset, COLOR_PRESETS["firefly"]).get(theme, COLOR_PRESETS["firefly"]["dark"])["accent"]

    def request_mood_sync(self):
        if self.ready and self.desktop_menu is not None:
            generation = getattr(self, "_mood_sync_generation", 0)
            self.view.page().runJavaScript(
                "window.fireAgentLive2DState?.lastMood || ''",
                lambda mood, expected=generation: self._sync_menu_mood(mood, generation=expected),
            )

    def _sync_menu_mood(self, mood, *, generation: int | None = None):
        if generation is not None and generation != getattr(self, "_mood_sync_generation", 0):
            return
        if not isinstance(mood, str) or not mood:
            return
        self.current_mood = mood
        if mood in PERSISTENT_MOODS:
            self._mood_reset_timer.stop()
        elif not self._mood_reset_timer.isActive():
            self._schedule_mood_reset(mood)
        menu = self.desktop_menu
        if menu is not None:
            try:
                menu.sync_mood(mood)
            except RuntimeError:
                pass

    def show_menu(self, position: QPoint):
        if self.desktop_menu is not None:
            try:
                self.desktop_menu.close()
            except RuntimeError:
                pass
            self.desktop_menu = None
        menu = FireflyDesktopMenu(self, theme=self.current_theme(), accent=self.current_accent())
        menu.destroyed.connect(lambda *_: setattr(self, "desktop_menu", None) if self.desktop_menu is menu else None)
        self.desktop_menu = menu
        menu.popup_at(position)
        self.request_mood_sync()

    def restart(self):
        self.restart_requested = True
        if not self.close():
            self.restart_requested = False

    def closeEvent(self, event):
        if self.conversation_window and (
            self.conversation_window.bridge.busy_id
            or self.conversation_window.settings.worker
            or getattr(self.conversation_window.settings, "quota_worker", None)
            or (
                getattr(self.conversation_window, "preferences", None) is not None
                and self.conversation_window.preferences.is_update_in_progress()
            )
        ):
            bridge = self.conversation_window.bridge
            action = tr("重启") if self.restart_requested else tr("退出")
            updating = (
                getattr(self.conversation_window, "preferences", None) is not None
                and self.conversation_window.preferences.is_update_in_progress()
            )
            bridge.notice = (
                tr("当前正在检查或安装更新，请等待完成后{action}。", action=action)
                if updating else
                tr("当前模型请求仍在进行，请等待完成后{action}。关闭对话窗口可暂时隐藏。", action=action)
            )
            bridge.publish()
            self.conversation_window.reveal()
            event.ignore()
            return
        if not self.check:
            if self.screen_companion is not None:
                self.screen_companion.stop()
            if self.speech_bubble is not None:
                self.speech_bubble.close()
                self.speech_bubble = None
            self.poll.stop()
            self.deadline.stop()
            self._system_move_active = False
            self._clear_drag_state()
            self._end_drag_optimization()
            self._bubble_reposition_timer.stop()
            self._position_save_timer.stop()
            self._persist_position()
            self.settings.setValue("width", self.width())
            self.settings.setValue("mirror_mode", self.mirror_mode)
            self.settings.sync()
        QApplication.instance().quit()
        event.accept()


_WEBENGINE_MEMORY_FLAGS = (
    "--js-flags=--max-old-space-size=192",
    "--disable-extensions",
    "--disable-background-networking",
    "--disable-component-update",
)
_DIRECT_COMPOSITION_FLAGS = frozenset({
    "--disable-direct-composition",
    "--enable-direct-composition",
})


def _configure_webengine_memory() -> str:
    """Apply conservative Chromium memory flags before QApplication initializes WebEngine."""
    existing = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
    tokens = existing.split() if existing else []
    flags = _WEBENGINE_MEMORY_FLAGS
    if os.name == "nt" and not any(token.split("=", 1)[0] in _DIRECT_COMPOSITION_FLAGS for token in tokens):
        flags += ("--disable-direct-composition",)
    for flag in flags:
        prefix = flag.split("=", 1)[0]
        if not any(token == flag or token.startswith(prefix + "=") for token in tokens):
            tokens.append(flag)
    merged = " ".join(tokens)
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = merged
    return merged


def _configure_webengine_profile() -> None:
    """Keep default WebEngine cache small and disable unused browser dictionaries."""
    profile = QWebEngineProfile.defaultProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setHttpCacheMaximumSize(8 * 1024 * 1024)
    profile.setPersistentCookiesPolicy(
        QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
    )
    profile.setSpellCheckEnabled(False)


def run_desktop(*, check: bool = False, screenshot: Path | None = None) -> int:
    # Native chrome (window titles, menu bar, pet controls) is built as soon as
    # QApplication exists, before PreferencesBridge can publish its language.
    apply_saved_language(DATA_ROOT / "preferences.ini")
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(DATA_ROOT / ("live2d-check.lock" if check else "desktop.lock")))
    if not lock.tryLock(0):
        raise ValueError(tr("FireFlyCCW Live2D 已在运行。"))
    _configure_webengine_memory()
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([])
    _configure_webengine_profile()
    app.setApplicationName("FireFlyCCW")
    icon_path = platform_support.app_icon_path()
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    server = None
    server_started = False
    live2d_enabled = True
    try:
        server = AssetServer()
        server.start()
        server_started = True
    except (ValueError, OSError):
        if check:
            lock.unlock()
            raise
        logger.warning("Live2D unavailable; starting conversation window standalone", exc_info=True)
        live2d_enabled = False
    restart_requested = False
    window = None
    conv = None
    menu_bar = None
    result = 1
    try:
        if live2d_enabled:
            try:
                window = Live2DWindow(server.url, check=check, screenshot=screenshot)
            except (ValueError, OSError):
                if check:
                    raise
                logger.warning(
                    "Live2D startup failed; starting conversation window standalone",
                    exc_info=True,
                )
                live2d_enabled = False
                window = None
        conv = None
        if not check or not live2d_enabled:
            from fireflyccw.conversation.window import ConversationWindow

            conv = ConversationWindow(desktop=window)
            conv._standalone_desktop = not live2d_enabled
            if window is not None:
                window.conversation_window = conv
                window.conversation_requested.connect(conv.reveal)
                conv.preferences.languageChanged.connect(window.retranslate)
                conv.bridge.mood.connect(window.set_mood)
                conv.preferences.screenCompanionChanged.connect(
                    lambda raw: window.configure_screen_companion(json.loads(raw))
                )
                window.configure_screen_companion(conv.preferences.current())
            conv.show()
        if window is not None:
            window.show()
        if conv is not None and platform_support.IS_MACOS:
            from fireflyccw.menu_bar import install_menu_bar

            menu_bar = install_menu_bar(conversation=conv, pet=window, app=app)
        result = app.exec()
        restart_requested = bool(
            (window and window.restart_requested)
            or (conv and getattr(conv, "restart_requested", False))
        )
    finally:
        if menu_bar is not None:
            menu_bar.close()
        if conv is not None:
            conv.shutdown()
            conv.close()
            conv.deleteLater()
        if window is not None:
            window.conversation_window = None
            try:
                if window.screen_companion is not None:
                    window.screen_companion.stop()
                if window.speech_bubble is not None:
                    window.speech_bubble.close()
                window.poll.stop()
                window.deadline.stop()
                window.tap_timer.stop()
                window._focus_timer.stop()
                window._drag_move_timer.stop()
                window._bubble_reposition_timer.stop()
                window._system_move_guard_timer.stop()
                window._position_save_timer.stop()
                window.view.stop()
                window.view.setUrl(QUrl("about:blank"))
            except RuntimeError:
                pass
            window.close()
            window.deleteLater()
        QThreadPool.globalInstance().waitForDone(3000)
        for _ in range(2):
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
        del conv, window
        gc.collect()
        if server is not None:
            if server_started:
                server.close()
            else:
                server.httpd.server_close()
        lock.unlock()
    # Release the database, asset server and single-instance lock before relaunching.
    if restart_requested and not check:
        environment = os.environ.copy()
        if "FIREFLY_DATA_DIR" in os.environ:
            environment["FIREFLY_DATA_DIR"] = str(Path(os.environ["FIREFLY_DATA_DIR"]).expanduser().resolve())
        restart_command = _restart_command()
        bundle_root = _packaged_bundle_root()
        subprocess.Popen(
            restart_command,
            cwd=str(bundle_root if restart_command[0].lower() == "cmd.exe" and bundle_root else PROJECT_ROOT),
            env=environment,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    return result
