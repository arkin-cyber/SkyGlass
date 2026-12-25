"""Skyglass floating desktop HUD (PyQt6 — crisp cool-neutral light utility UI)."""
from __future__ import annotations

import math
import threading
from typing import Any

from PyQt6.QtCore import (
    QObject,
    QPoint,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from google import genai

from skyglass.app_index import warm_app_index
from skyglass.audio import SpeakerTTS, VoiceCommandRecorder
from skyglass.capture import (
    ScreenCapturer,
    get_monitor,
    list_monitors,
    set_window_exclude_from_capture,
)
from skyglass.config import (
    NATURAL_VOICES,
    PROVIDER_IDS,
    PROVIDERS,
    VOICES,
    SkyglassConfig,
    mask_api_key,
    profile_capture_params,
)
from skyglass.controller import OverlayCallbacks, PCController
from skyglass.engines import AgentEngine, EngineEvent, LiveEngine, format_ms
from skyglass.overlay import DesktopOverlay
from skyglass.providers import AnthropicEngine, OpenAICompatEngine, discover_provider_models
from skyglass.startup import create_desktop_shortcut, is_startup_enabled, set_startup_enabled

try:
    from pynput import keyboard as pynput_kb
except Exception:
    pynput_kb = None  # type: ignore[assignment]


_QUICK_PROMPTS = [
    ("What's on my screen?", "ask"),
    ("Point to Wi-Fi settings", "guide"),
    ("Open Notepad & write a todo", "do"),
    ("Check CPU & disk space", "do"),
]

_STYLESHEET = """
QWidget {
    font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", sans-serif;
    color: #111827;
    font-size: 13px;
}
QFrame#Shell {
    background-color: rgba(247, 248, 250, 250);
    border: 1px solid #D5DAE1;
    border-radius: 14px;
}
QFrame#PillShell {
    background-color: rgba(250, 251, 252, 252);
    border: 1px solid #CFD5DD;
    border-radius: 27px;
}
QFrame#Card {
    background-color: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QFrame#ConfirmBar {
    background-color: #FFFFFF;
    border: 1px solid #D5DAE1;
    border-left: 3px solid #D97706;
    border-radius: 9px;
}
QFrame#Composer {
    background-color: #FFFFFF;
    border: 1px solid #CFD5DD;
    border-radius: 11px;
}
QFrame#ModeRail {
    background-color: #EBEEF2;
    border: 1px solid #E1E5EA;
    border-radius: 9px;
}
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 7px;
    padding: 5px 10px;
    color: #1F2937;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #F3F4F6;
    border-color: #BCC3CC;
}
QPushButton:pressed {
    background-color: #E5E7EB;
}
QPushButton#IconBtn {
    background-color: transparent;
    border: none;
    border-radius: 6px;
    padding: 4px;
    color: #6B7280;
    font-size: 14px;
}
QPushButton#IconBtn:hover {
    background-color: #E9ECEF;
    color: #111827;
}
QPushButton#ModeBtn {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 3px 10px;
    color: #4B5563;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#ModeBtn:hover {
    color: #111827;
}
QPushButton#ModeBtn[active="true"] {
    background-color: #FFFFFF;
    color: #111827;
    font-weight: 600;
    border: 1px solid #D1D5DB;
}
QPushButton#PrimaryBtn {
    background-color: #2563EB;
    border: 1px solid #1D4ED8;
    border-radius: 7px;
    color: #FFFFFF;
    font-weight: 600;
    padding: 6px 14px;
}
QPushButton#PrimaryBtn:hover {
    background-color: #1D4ED8;
}
QPushButton#PrimaryBtn:pressed {
    background-color: #1E40AF;
}
QPushButton#VoiceBtn {
    background-color: #F3F4F6;
    border: 1px solid #D1D5DB;
    border-radius: 7px;
    color: #1F2937;
    font-weight: 500;
    padding: 6px 11px;
}
QPushButton#VoiceBtn:hover {
    background-color: #E5E7EB;
    color: #111827;
}
QPushButton#VoiceBtn[active="true"] {
    background-color: #2563EB;
    border-color: #1D4ED8;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton#LiveBtn {
    background-color: #ECFDF5;
    border: 1px solid #A7F3D0;
    border-radius: 7px;
    color: #065F46;
    font-weight: 600;
    padding: 6px 11px;
}
QPushButton#LiveBtn:hover {
    background-color: #D1FAE5;
}
QPushButton#LiveBtn[active="true"] {
    background-color: #047857;
    border-color: #065F46;
    color: #FFFFFF;
}
QPushButton#StopBtn {
    background-color: #FFF1F2;
    border: 1px solid #FECDD3;
    border-radius: 7px;
    color: #BE123C;
    font-weight: 600;
    padding: 6px 11px;
}
QPushButton#StopBtn:hover {
    background-color: #FFE4E6;
    border-color: #FDA4AF;
}
QPushButton#AllowBtn {
    background-color: #111827;
    border: 1px solid #111827;
    border-radius: 7px;
    color: #FFFFFF;
    font-weight: 600;
    padding: 5px 12px;
}
QPushButton#AllowBtn:hover {
    background-color: #1F2937;
}
QPushButton#ChipBtn {
    background-color: #F8F9FB;
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    padding: 8px 11px;
    color: #1F2937;
    text-align: left;
    font-size: 12px;
    font-weight: 500;
}
QPushButton#ChipBtn:hover {
    background-color: #EFF6FF;
    border-color: #BFDBFE;
    color: #1E3A8A;
}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {
    background-color: #FFFFFF;
    border: 1px solid #D1D5DB;
    border-radius: 7px;
    padding: 6px 9px;
    color: #111827;
    selection-background-color: #DBEAFE;
    selection-color: #1E3A8A;
}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #2563EB;
}
QLineEdit#PromptInput {
    background-color: transparent;
    border: none;
    padding: 6px 4px;
    font-size: 13px;
    color: #111827;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    border: 1px solid #D1D5DB;
    selection-background-color: #EFF6FF;
    selection-color: #1E3A8A;
    color: #111827;
}
QCheckBox {
    spacing: 8px;
    color: #1F2937;
    font-size: 12.5px;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid #9CA3AF;
    background-color: #FFFFFF;
}
QCheckBox::indicator:checked {
    background-color: #2563EB;
    border-color: #1D4ED8;
}
QWidget#TransparentPane {
    background: transparent;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollBar:vertical {
    background: transparent;
    width: 6px;
    margin: 2px 0;
}
QScrollBar::handle:vertical {
    background: #CBD5E1;
    border-radius: 3px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: #94A3B8;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
    background: transparent;
}
QSlider::groove:horizontal {
    height: 4px;
    background: #E5E7EB;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: #2563EB;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #FFFFFF;
    border: 1.5px solid #2563EB;
    width: 13px;
    height: 13px;
    margin: -5px 0;
    border-radius: 7px;
}
QMenu {
    background-color: #FFFFFF;
    border: 1px solid #D1D5DB;
    padding: 4px;
    color: #111827;
}
QMenu::item {
    padding: 6px 14px;
    border-radius: 5px;
}
QMenu::item:selected {
    background-color: #EFF6FF;
    color: #1D4ED8;
}
"""


class StatusOrb(QWidget):
    """Minimal geometric status dot (zero neon glow)."""

    def __init__(self, size: int = 18, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._state = "idle"
        self._phase = 0.0
        self._level = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_state(self, state: str) -> None:
        self._state = state
        self.update()

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, level))
        self.update()

    def _tick(self) -> None:
        if self._state in ("working", "live"):
            self._phase += 0.25
            self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        color_map = {
            "idle": "#64748B",
            "working": "#2563EB",
            "live": "#047857",
            "confirm": "#D97706",
            "error": "#BE123C",
            "nokey": "#9CA3AF",
        }
        col = QColor(color_map.get(self._state, "#64748B"))

        if self._state in ("working", "live"):
            pulse = (math.sin(self._phase) + 1.0) * 0.5
            ring_r = min(self.width(), self.height()) * (0.34 + 0.11 * pulse + 0.08 * self._level)
            ring = QColor(col)
            ring.setAlpha(int(95 * (1.0 - 0.35 * pulse)))
            p.setPen(QPen(ring, 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2))

        dot_r = min(self.width(), self.height()) * 0.24
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawEllipse(QRectF(cx - dot_r, cy - dot_r, dot_r * 2, dot_r * 2))
        p.end()


class MicLevelBar(QWidget):
    """Thin flat audio level bar shown during Voice Command / Live Voice."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(3)
        self._level = 0.0

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, level))
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#E5E7EB"))
        p.drawRoundedRect(QRectF(0, 0, w, h), 1.5, 1.5)
        if self._level > 0.01:
            fw = max(6.0, w * self._level)
            p.setBrush(QColor("#047857"))
            p.drawRoundedRect(QRectF(0, 0, fw, h), 1.5, 1.5)
        p.end()


class _HistoryLineEdit(QLineEdit):
    """QLineEdit supporting Up/Down arrow recall of previous prompts."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._history: list[str] = []
        self._idx = -1
        self._draft = ""

    def push_history(self, text: str) -> None:
        clean = (text or "").strip()
        if not clean:
            return
        if not self._history or self._history[-1] != clean:
            self._history.append(clean)
            if len(self._history) > 50:
                self._history = self._history[-50:]
        self._idx = -1
        self._draft = ""

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Up and self._history:
            if self._idx == -1:
                self._draft = self.text()
                self._idx = len(self._history) - 1
            elif self._idx > 0:
                self._idx -= 1
            self.setText(self._history[self._idx])
            return
        if event.key() == Qt.Key.Key_Down and self._idx != -1:
            if self._idx < len(self._history) - 1:
                self._idx += 1
                self.setText(self._history[self._idx])
            else:
                self._idx = -1
                self.setText(self._draft)
            return
        super().keyPressEvent(event)


class _SignalBridge(QObject):
    engine_event = pyqtSignal(object)
    confirm_request = pyqtSignal(str, str, dict)
    box_signal = pyqtSignal(float, float, float, float, str, str, float)
    point_signal = pyqtSignal(float, float, str, str, float)
    arrow_signal = pyqtSignal(float, float, float, float, str, str, float)
    ripple_signal = pyqtSignal(float, float, str)
    clear_signal = pyqtSignal()
    models_discovered = pyqtSignal(str, bool, str, list, list)
    hotkey_toggle_hud = pyqtSignal()
    hotkey_voice_cmd = pyqtSignal()
    hotkey_toggle_live = pyqtSignal()
    hotkey_emergency_stop = pyqtSignal()
    voice_wav_ready = pyqtSignal(bytes)
    voice_error = pyqtSignal(str)
    voice_level = pyqtSignal(float)


def _make_tray_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor("#D1D5DB"), 2.5))
    p.setBrush(QColor("#FFFFFF"))
    p.drawRoundedRect(QRectF(5, 5, 54, 54), 14, 14)
    p.setPen(QPen(QColor("#2563EB"), 4.5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QRectF(17, 17, 30, 30))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2563EB"))
    p.drawEllipse(QRectF(26, 26, 12, 12))
    p.end()
    return QIcon(pix)


class SkyglassHUD(QWidget):
    """Main floating obsidian-glass control dock for Skyglass."""

    def __init__(self, config: SkyglassConfig | None = None, *, enable_hotkeys: bool = True, enable_tray: bool = True) -> None:
        super().__init__(None)
        self.cfg = config or SkyglassConfig.load()
        self._expanded = True
        self._drag_offset: QPoint | None = None
        self._confirm_event = threading.Event()
        self._confirm_result = False
        self._live_state = "off"
        self._agent_engine: Any = None
        self._live_engine: LiveEngine | None = None
        self._draft_provider: str = self.cfg.provider
        self._draft_keys: dict[str, str] = {}
        self._draft_base_urls: dict[str, str] = {}
        self._draft_models: dict[str, str] = {}
        self._hotkey_listener = None
        self._cached_client: Any = None
        self._cached_client_key = ""
        self._cached_live_client: Any = None
        self._cached_live_client_key = ""
        self._tts = SpeakerTTS(voice=self.cfg.tts_voice, rate=self.cfg.tts_rate)
        self._recorder = VoiceCommandRecorder(
            on_complete=lambda wav: self.bridge.voice_wav_ready.emit(wav),
            on_level=lambda lvl: self.bridge.voice_level.emit(lvl),
            on_error=lambda err: self.bridge.voice_error.emit(err),
        )

        self.capturer = ScreenCapturer(
            monitor_index=self.cfg.monitor_index,
            max_width=self.cfg.max_frame_width,
            quality=self.cfg.jpeg_quality,
        )
        self.overlay = DesktopOverlay(
            monitor=self.capturer.get_active_monitor(),
            exclude_from_capture=self.cfg.exclude_from_capture,
        )
        self.bridge = _SignalBridge()

        overlay_cb = OverlayCallbacks(
            show_box=lambda x1, y1, x2, y2, lbl, col, dur: self.bridge.box_signal.emit(x1, y1, x2, y2, lbl, col, dur),
            show_point=lambda x, y, lbl, col, dur: self.bridge.point_signal.emit(x, y, lbl, col, dur),
            show_arrow=lambda fx, fy, tx, ty, lbl, col, dur: self.bridge.arrow_signal.emit(fx, fy, tx, ty, lbl, col, dur),
            show_ripple=lambda x, y, col: self.bridge.ripple_signal.emit(x, y, col),
            clear_annotations=lambda: self.bridge.clear_signal.emit(),
        )
        self.controller = PCController(
            capturer=self.capturer,
            overlay=overlay_cb,
            confirm_callback=self._request_confirmation_from_worker,
            on_override=lambda msg: self.bridge.engine_event.emit(EngineEvent("status", msg)),
            mode=self.cfg.mode,
            safety_level=self.cfg.safety_level,
            mouse_override_enabled=self.cfg.mouse_override_enabled,
            mouse_override_distance_px=self.cfg.mouse_override_distance_px,
            smooth_cursor=self.cfg.smooth_cursor,
            show_click_ripples=self.cfg.show_click_ripples,
        )

        self._connect_signals()
        self._init_window_flags()
        self.setStyleSheet(_STYLESHEET)
        self._build_ui()
        self._apply_config_to_ui()
        self._positioned = False
        self._position_initial()

        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self._init_tray()
        else:
            self._tray = None

        if enable_hotkeys:
            self._init_hotkeys()
        if enable_hotkeys:
            # Pre-warm PowerShell session and Windows app index in the background
            self.controller.warm_shell()
            warm_app_index()

    # --- Setup ---

    def _init_window_flags(self) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self.cfg.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("Skyglass")

    def _connect_signals(self) -> None:
        self.bridge.engine_event.connect(self._on_engine_event)
        self.bridge.confirm_request.connect(self._show_confirm_bar)
        self.bridge.box_signal.connect(self.overlay.add_box)
        self.bridge.point_signal.connect(self.overlay.add_point)
        self.bridge.arrow_signal.connect(self.overlay.add_arrow)
        self.bridge.ripple_signal.connect(self.overlay.add_ripple)
        self.bridge.clear_signal.connect(self.overlay.clear_all)
        self.bridge.models_discovered.connect(self._on_models_discovered)
        self.bridge.hotkey_toggle_hud.connect(self.toggle_visibility)
        self.bridge.hotkey_voice_cmd.connect(self.toggle_voice_command)
        self.bridge.hotkey_toggle_live.connect(self.start_live_popup)
        self.bridge.hotkey_emergency_stop.connect(self.stop_all)
        self.bridge.voice_wav_ready.connect(self._on_voice_wav_ready)
        self.bridge.voice_error.connect(self._on_voice_error)
        self.bridge.voice_level.connect(self._on_voice_level)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(0)

        self._view_stack = QStackedWidget()
        root.addWidget(self._view_stack)

        self._view_stack.addWidget(self._build_pill_view())       # index 0: collapsed pill
        self._view_stack.addWidget(self._build_expanded_view())   # index 1: expanded deck
        self._view_stack.setCurrentIndex(1)
        self.resize(498, 628)

    def _build_pill_view(self) -> QWidget:
        pill = QFrame()
        pill.setObjectName("PillShell")
        pill.setFixedSize(486, 54)
        lay = QHBoxLayout(pill)
        lay.setContentsMargins(14, 6, 10, 6)
        lay.setSpacing(8)

        self._pill_orb = StatusOrb(22)
        lay.addWidget(self._pill_orb)

        self._pill_status = QLabel("Ready")
        self._pill_status.setStyleSheet("color: #111827; font-weight: 600; font-size: 12.5px;")
        self._pill_status.setMinimumWidth(130)
        self._pill_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay.addWidget(self._pill_status, 1)

        self._pill_mode = QLabel("DO")
        self._pill_mode.setStyleSheet(
            "background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE;"
            "border-radius: 6px; padding: 2px 7px; font-size: 10px; font-weight: 700;"
        )
        lay.addWidget(self._pill_mode)

        self._pill_voice_btn = QPushButton("Speak")
        self._pill_voice_btn.setObjectName("VoiceBtn")
        self._pill_voice_btn.setProperty("active", "false")
        self._pill_voice_btn.setFixedHeight(32)
        self._pill_voice_btn.setToolTip("Speak one command (Ctrl+Alt+V)")
        self._pill_voice_btn.clicked.connect(self.toggle_voice_command)
        lay.addWidget(self._pill_voice_btn)

        self._pill_live_btn = QPushButton("Live")
        self._pill_live_btn.setObjectName("LiveBtn")
        self._pill_live_btn.setProperty("active", "false")
        self._pill_live_btn.setFixedHeight(32)
        self._pill_live_btn.clicked.connect(self.toggle_live)
        lay.addWidget(self._pill_live_btn)

        self._pill_stop_btn = QPushButton("Stop")
        self._pill_stop_btn.setObjectName("StopBtn")
        self._pill_stop_btn.setFixedHeight(32)
        self._pill_stop_btn.clicked.connect(self.stop_all)
        self._pill_stop_btn.hide()
        lay.addWidget(self._pill_stop_btn)

        expand_btn = QPushButton("⌄")
        expand_btn.setObjectName("IconBtn")
        expand_btn.setStyleSheet("font-size: 18px; padding-bottom: 6px; color: #4B5563;")
        expand_btn.setToolTip("Expand Skyglass")
        expand_btn.setFixedSize(30, 30)
        expand_btn.clicked.connect(lambda: self.set_expanded(True))
        lay.addWidget(expand_btn)

        return pill

    def _build_expanded_view(self) -> QWidget:
        shell = QFrame()
        shell.setObjectName("Shell")
        outer = QVBoxLayout(shell)
        outer.setContentsMargins(14, 12, 14, 12)
        outer.setSpacing(10)

        # --- Header (draggable) ---
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        self._orb = StatusOrb(22)
        hdr.addWidget(self._orb)

        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        title = QLabel("Skyglass")
        title.setStyleSheet("font-size: 14px; font-weight: 700; color: #111827; letter-spacing: -0.1px;")
        self._status_lbl = QLabel("Ready")
        self._status_lbl.setStyleSheet("font-size: 11px; color: #6B7280;")
        title_col.addWidget(title)
        title_col.addWidget(self._status_lbl)
        hdr.addLayout(title_col, 1)

        # Mode segmented pill
        mode_rail = QFrame()
        mode_rail.setObjectName("ModeRail")
        ml = QHBoxLayout(mode_rail)
        ml.setContentsMargins(3, 3, 3, 3)
        ml.setSpacing(2)
        self._mode_buttons: dict[str, QPushButton] = {}
        _mode_tips = {
            "do": "Full PC control (also answers questions & highlights)",
            "guide": "Visual coaching only — draws rings & arrows without clicking",
            "ask": "Read-only — answers questions without controlling your PC",
        }
        for key, label in (("do", "Do"), ("guide", "Guide"), ("ask", "Ask")):
            b = QPushButton(label)
            b.setObjectName("ModeBtn")
            b.setProperty("active", "false")
            b.setToolTip(_mode_tips[key])
            b.clicked.connect(lambda _=False, m=key: self.set_mode(m))
            ml.addWidget(b)
            self._mode_buttons[key] = b
        hdr.addWidget(mode_rail)

        self._settings_btn = QPushButton("⚙")
        self._settings_btn.setObjectName("IconBtn")
        self._settings_btn.setToolTip("Settings & AI Provider Keys")
        self._settings_btn.setFixedSize(28, 28)
        self._settings_btn.clicked.connect(self._toggle_settings)
        hdr.addWidget(self._settings_btn)

        collapse_btn = QPushButton("—")
        collapse_btn.setObjectName("IconBtn")
        collapse_btn.setToolTip("Collapse to floating pill")
        collapse_btn.setFixedSize(28, 28)
        collapse_btn.clicked.connect(lambda: self.set_expanded(False))
        hdr.addWidget(collapse_btn)

        hide_btn = QPushButton("✕")
        hide_btn.setObjectName("IconBtn")
        hide_btn.setToolTip("Hide to system tray (Ctrl+Space to reopen)")
        hide_btn.setFixedSize(28, 28)
        hide_btn.clicked.connect(self.hide)
        hdr.addWidget(hide_btn)

        outer.addLayout(hdr)

        # --- Subtle context strip (key indicator + display + mic meter) ---
        ctx = QHBoxLayout()
        ctx.setSpacing(8)
        self._key_badge = QPushButton("● API key not set")
        self._key_badge.setStyleSheet(
            "background: #F3F4F6; border: 1px solid #D1D5DB;"
            "border-radius: 6px; padding: 2px 8px; color: #374151; font-size: 11px; font-weight: 600;"
        )
        self._key_badge.clicked.connect(lambda: self._open_settings(True))
        ctx.addWidget(self._key_badge)

        self._display_badge = QLabel("")
        self._display_badge.setStyleSheet("font-size: 11px; color: #6B7280;")
        ctx.addWidget(self._display_badge, 1)

        self._mouse_override_btn = QPushButton("Mouse override: Off")
        self._mouse_override_btn.setCheckable(True)
        self._mouse_override_btn.setToolTip("When On, moving your mouse interrupts running actions")
        self._mouse_override_btn.clicked.connect(lambda checked: self.set_mouse_override(checked, save=True))
        ctx.addWidget(self._mouse_override_btn)

        self._clear_chat_btn = QPushButton("Clear chat")
        self._clear_chat_btn.setStyleSheet(
            "background: transparent; border: none; color: #6B7280; font-size: 11px; padding: 2px 4px;"
        )
        self._clear_chat_btn.clicked.connect(self._clear_feed)
        ctx.addWidget(self._clear_chat_btn)

        self._clear_overlay_btn = QPushButton("Marks")
        self._clear_overlay_btn.setToolTip("Clear on-screen marks")
        self._clear_overlay_btn.setStyleSheet(
            "background: transparent; border: none; color: #6B7280; font-size: 11px; padding: 2px 4px;"
        )
        self._clear_overlay_btn.clicked.connect(self.overlay.clear_all)
        ctx.addWidget(self._clear_overlay_btn)
        outer.addLayout(ctx)

        self._mic_bar = MicLevelBar()
        self._mic_bar.hide()
        outer.addWidget(self._mic_bar)

        # --- Inner stacked pages: Chat/Activity (0) & Settings (1) ---
        self._inner_stack = QStackedWidget()
        self._inner_stack.addWidget(self._build_chat_page())
        self._inner_stack.addWidget(self._build_settings_page())
        outer.addWidget(self._inner_stack, 1)

        return shell

    def _build_chat_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        # Scrollable activity feed
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._feed_container = QWidget()
        self._feed_container.setObjectName("TransparentPane")
        self._feed_layout = QVBoxLayout(self._feed_container)
        self._feed_layout.setContentsMargins(2, 4, 4, 4)
        self._feed_layout.setSpacing(8)

        # Welcome / quick-prompt empty state
        self._empty_state = QFrame()
        self._empty_state.setObjectName("Card")
        es = QVBoxLayout(self._empty_state)
        es.setContentsMargins(14, 14, 14, 14)
        es.setSpacing(8)
        es_title = QLabel("Control or understand anything on your screen.")
        es_title.setStyleSheet("font-size: 13.5px; font-weight: 600; color: #111827;")
        es_title.setWordWrap(True)
        es_sub = QLabel(
            "Type a task, press Speak for a voice command, or start Live. "
            "Press Ctrl+Alt+Shift+X anytime to stop."
        )
        es_sub.setStyleSheet("font-size: 11.5px; color: #6B7280; line-height: 1.4;")
        es_sub.setWordWrap(True)
        es.addWidget(es_title)
        es.addWidget(es_sub)

        for prompt_text, mode_hint in _QUICK_PROMPTS:
            chip = QPushButton(f"{prompt_text.replace('&', '&&')}")
            chip.setObjectName("ChipBtn")
            chip.clicked.connect(lambda _=False, t=prompt_text, m=mode_hint: self._run_quick_prompt(t, m))
            es.addWidget(chip)

        self._feed_layout.addWidget(self._empty_state)
        self._feed_layout.addStretch(1)
        self._scroll.setWidget(self._feed_container)
        lay.addWidget(self._scroll, 1)

        # Inline safety confirmation banner (hidden by default)
        self._confirm_bar = QFrame()
        self._confirm_bar.setObjectName("ConfirmBar")
        cb = QVBoxLayout(self._confirm_bar)
        cb.setContentsMargins(12, 10, 12, 10)
        cb.setSpacing(6)
        self._confirm_title = QLabel("Confirm action")
        self._confirm_title.setStyleSheet("font-size: 12px; font-weight: 700; color: #92400E;")
        self._confirm_detail = QLabel("")
        self._confirm_detail.setStyleSheet(
            "font-family: 'Cascadia Mono', 'Consolas', monospace; font-size: 11px;"
            "color: #1F2937; background: #F3F4F6; border: 1px solid #E5E7EB; border-radius: 6px; padding: 6px 8px;"
        )
        self._confirm_detail.setWordWrap(True)
        cb_btns = QHBoxLayout()
        cb_btns.setSpacing(6)
        allow_btn = QPushButton("Allow once")
        allow_btn.setObjectName("AllowBtn")
        allow_btn.clicked.connect(lambda: self._resolve_confirmation(True))
        always_btn = QPushButton("Always allow")
        always_btn.setToolTip("Disable confirmation prompts permanently (Safety → Off)")
        always_btn.clicked.connect(self._always_allow_and_approve)
        deny_btn = QPushButton("Deny")
        deny_btn.clicked.connect(lambda: self._resolve_confirmation(False))
        cb_btns.addWidget(allow_btn)
        cb_btns.addWidget(always_btn)
        cb_btns.addWidget(deny_btn)
        cb_btns.addStretch(1)
        cb.addWidget(self._confirm_title)
        cb.addWidget(self._confirm_detail)
        cb.addLayout(cb_btns)
        self._confirm_bar.hide()
        lay.addWidget(self._confirm_bar)

        # Composer dock
        composer = QFrame()
        composer.setObjectName("Composer")
        cl = QVBoxLayout(composer)
        cl.setContentsMargins(10, 6, 8, 8)
        cl.setSpacing(6)

        self._prompt_input = _HistoryLineEdit()
        self._prompt_input.setObjectName("PromptInput")
        self._prompt_input.setPlaceholderText("Ask about your screen or tell Skyglass what to do…")
        self._prompt_input.returnPressed.connect(self._on_submit_text)
        cl.addWidget(self._prompt_input)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self._speak_btn = QPushButton("● Speak")
        self._speak_btn.setObjectName("VoiceBtn")
        self._speak_btn.setProperty("active", "false")
        self._speak_btn.setToolTip("Speak a quick command (auto-stops when silent) — Ctrl+Alt+V")
        self._speak_btn.clicked.connect(self.toggle_voice_command)
        btn_row.addWidget(self._speak_btn)

        self._live_btn = QPushButton("● Live")
        self._live_btn.setObjectName("LiveBtn")
        self._live_btn.setProperty("active", "false")
        self._live_btn.setToolTip("Continuous real-time voice + screen stream (Ctrl+Alt+L)")
        self._live_btn.clicked.connect(self.toggle_live)
        btn_row.addWidget(self._live_btn)

        self._mute_btn = QPushButton("Mute")
        self._mute_btn.setCheckable(True)
        self._mute_btn.toggled.connect(self._on_mute_toggled)
        self._mute_btn.hide()
        btn_row.addWidget(self._mute_btn)

        btn_row.addStretch(1)

        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setObjectName("StopBtn")
        self._stop_btn.setToolTip("Emergency stop (Ctrl+Alt+Shift+X or Esc)")
        self._stop_btn.clicked.connect(self.stop_all)
        self._stop_btn.hide()
        btn_row.addWidget(self._stop_btn)

        self._send_btn = QPushButton("Run →")
        self._send_btn.setObjectName("PrimaryBtn")
        self._send_btn.clicked.connect(self._on_submit_text)
        btn_row.addWidget(self._send_btn)

        cl.addLayout(btn_row)
        lay.addWidget(composer)

        hint = QLabel("Ctrl+Space HUD · Ctrl+Alt+V Speak · Ctrl+Alt+L Live · Ctrl+Alt+Shift+X Stop")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("font-size: 10px; color: #6B7280; padding-top: 1px;")
        lay.addWidget(hint)

        return page

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(8)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("TransparentPane")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(2, 2, 6, 8)
        lay.setSpacing(10)

        def _section(text: str) -> QLabel:
            lbl = QLabel(text.upper())
            lbl.setStyleSheet("font-size: 10.5px; font-weight: 700; color: #6B7280; letter-spacing: 0.7px; margin-top: 4px;")
            return lbl

        # AI Provider & API Key card
        lay.addWidget(_section("AI Provider & API Key"))
        key_card = QFrame()
        key_card.setObjectName("Card")
        kc = QVBoxLayout(key_card)
        kc.setContentsMargins(12, 10, 12, 10)
        kc.setSpacing(7)

        prov_row = QHBoxLayout()
        prov_row.setSpacing(8)
        prov_row.addWidget(QLabel("Provider:"))
        self._provider_combo = QComboBox()
        for pid in PROVIDER_IDS:
            self._provider_combo.addItem(str(PROVIDERS[pid]["label"]), pid)
        self._provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        prov_row.addWidget(self._provider_combo, 1)
        kc.addLayout(prov_row)

        self._provider_cap_lbl = QLabel("")
        self._provider_cap_lbl.setStyleSheet("font-size: 11px; color: #374151;")
        self._provider_cap_lbl.setWordWrap(True)
        kc.addWidget(self._provider_cap_lbl)

        self._base_url_widget = QWidget()
        self._base_url_widget.setObjectName("TransparentPane")
        bu_lay = QHBoxLayout(self._base_url_widget)
        bu_lay.setContentsMargins(0, 0, 0, 0)
        bu_lay.setSpacing(6)
        bu_lay.addWidget(QLabel("Base URL:"))
        self._base_url_edit = QLineEdit()
        self._base_url_edit.setPlaceholderText("http://localhost:11434/v1")
        bu_lay.addWidget(self._base_url_edit, 1)
        kc.addWidget(self._base_url_widget)

        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self._api_key_edit = QLineEdit()
        self._api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_key_edit.setPlaceholderText("Paste AIza… key from Google AI Studio")
        key_row.addWidget(self._api_key_edit, 1)

        show_btn = QPushButton("Show")
        show_btn.setCheckable(True)
        show_btn.toggled.connect(
            lambda checked: self._api_key_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        key_row.addWidget(show_btn)
        kc.addLayout(key_row)

        self._test_key_btn = QPushButton("Test Key && Discover Models")
        self._test_key_btn.setObjectName("PrimaryBtn")
        self._test_key_btn.clicked.connect(self._on_test_key)
        kc.addWidget(self._test_key_btn)

        self._key_test_status = QLabel("Encrypted locally with Windows DPAPI.")
        self._key_test_status.setStyleSheet("font-size: 11px; color: #6B7280;")
        self._key_test_status.setWordWrap(True)
        kc.addWidget(self._key_test_status)
        lay.addWidget(key_card)

        # Models & Voice
        lay.addWidget(_section("Models & Voice"))
        model_card = QFrame()
        model_card.setObjectName("Card")
        mc = QVBoxLayout(model_card)
        mc.setContentsMargins(12, 10, 12, 10)
        mc.setSpacing(8)

        mc.addWidget(QLabel("Agent model (typed / step-by-step):"))
        self._agent_model_combo = QComboBox()
        self._agent_model_combo.setEditable(True)
        mc.addWidget(self._agent_model_combo)

        self._live_model_lbl = QLabel("Live model (Gemini real-time voice + screen):")
        mc.addWidget(self._live_model_lbl)
        self._live_model_combo = QComboBox()
        self._live_model_combo.setEditable(True)
        mc.addWidget(self._live_model_combo)

        self._live_note_lbl = QLabel("")
        self._live_note_lbl.setStyleSheet("font-size: 10.5px; color: #6B7280;")
        self._live_note_lbl.setWordWrap(True)
        mc.addWidget(self._live_note_lbl)

        voice_row = QHBoxLayout()
        voice_row.addWidget(QLabel("Live Gemini voice:"))
        self._voice_combo = QComboBox()
        self._voice_combo.addItems(VOICES)
        voice_row.addWidget(self._voice_combo, 1)
        mc.addLayout(voice_row)

        tts_row = QHBoxLayout()
        tts_row.addWidget(QLabel("Natural voice (Speak):"))
        self._tts_voice_combo = QComboBox()
        for label, vid in NATURAL_VOICES:
            self._tts_voice_combo.addItem(label, vid)
        tts_row.addWidget(self._tts_voice_combo, 1)
        preview_btn = QPushButton("Preview")
        preview_btn.setToolTip("Hear a quick sample of this neural voice")
        preview_btn.clicked.connect(lambda: self._tts.preview(str(self._tts_voice_combo.currentData())))
        tts_row.addWidget(preview_btn)
        mc.addLayout(tts_row)
        lay.addWidget(model_card)

        # Capture & Control
        lay.addWidget(_section("Screen & Speed"))
        cap_card = QFrame()
        cap_card.setObjectName("Card")
        cc = QVBoxLayout(cap_card)
        cc.setContentsMargins(12, 10, 12, 10)
        cc.setSpacing(8)

        mon_row = QHBoxLayout()
        mon_row.addWidget(QLabel("Display:"))
        self._monitor_combo = QComboBox()
        self._monitors = list_monitors()
        for m in self._monitors:
            self._monitor_combo.addItem(m.label, m.index)
        mon_row.addWidget(self._monitor_combo, 1)
        cc.addLayout(mon_row)

        speed_row = QHBoxLayout()
        speed_row.addWidget(QLabel("Speed profile:"))
        self._speed_combo = QComboBox()
        self._speed_combo.addItem("Lightning (fastest — 896px, LOW res, minimal think)", "lightning")
        self._speed_combo.addItem("Turbo (fast — 1088px, MEDIUM res, minimal think)", "turbo")
        self._speed_combo.addItem("Balanced (low thinking, 1280px frames)", "balanced")
        self._speed_combo.addItem("Deep (slow — full thinking, 1600px frames)", "deep")
        speed_row.addWidget(self._speed_combo, 1)
        cc.addLayout(speed_row)

        fps_row = QHBoxLayout()
        self._fps_label = QLabel("Live FPS: 1.5")
        fps_row.addWidget(self._fps_label)
        self._fps_slider = QSlider(Qt.Orientation.Horizontal)
        self._fps_slider.setRange(5, 40)
        self._fps_slider.valueChanged.connect(lambda v: self._fps_label.setText(f"Live FPS: {v / 10:.1f}"))
        fps_row.addWidget(self._fps_slider, 1)
        cc.addLayout(fps_row)

        steps_row = QHBoxLayout()
        steps_row.addWidget(QLabel("Max agent steps:"))
        self._steps_spin = QSpinBox()
        self._steps_spin.setRange(5, 60)
        steps_row.addWidget(self._steps_spin)
        steps_row.addStretch(1)
        cc.addLayout(steps_row)
        lay.addWidget(cap_card)

        # Safety
        lay.addWidget(_section("Safety & Behavior"))
        safe_card = QFrame()
        safe_card.setObjectName("Card")
        sc = QVBoxLayout(safe_card)
        sc.setContentsMargins(12, 10, 12, 10)
        sc.setSpacing(7)

        safety_row = QHBoxLayout()
        safety_row.addWidget(QLabel("Prompts:"))
        self._safety_combo = QComboBox()
        self._safety_combo.addItem("Destructive only (normal PS auto-runs)", "destructive")
        self._safety_combo.addItem("Off — never ask (Turbo)", "off")
        self._safety_combo.addItem("Strict (ask for every PS & overwrite)", "strict")
        safety_row.addWidget(self._safety_combo, 1)
        sc.addLayout(safety_row)

        self._chk_override = QCheckBox("Pause if I move the mouse (off by default — use Stop hotkey instead)")
        self._chk_smooth = QCheckBox("Smooth mouse glide (slower animations)")
        self._chk_ripples = QCheckBox("Show click ripples & glowing screen frame")
        self._chk_exclude = QCheckBox("Hide Skyglass from screenshots sent to AI")
        self._chk_ontop = QCheckBox("Keep Skyglass always on top")
        for chk in (self._chk_override, self._chk_smooth, self._chk_ripples, self._chk_exclude, self._chk_ontop):
            sc.addWidget(chk)
        lay.addWidget(safe_card)

        # Background App & Voice Mode
        lay.addWidget(_section("Background App & Voice"))
        bg_card = QFrame()
        bg_card.setObjectName("Card")
        bc = QVBoxLayout(bg_card)
        bc.setContentsMargins(12, 10, 12, 10)
        bc.setSpacing(7)
        self._chk_bg_start = QCheckBox("Start silently in system tray (background mode)")
        self._chk_startup = QCheckBox("Launch Skyglass automatically with Windows")
        self._chk_speak_replies = QCheckBox("Speak reply aloud in Voice Command mode")
        for chk in (self._chk_bg_start, self._chk_startup, self._chk_speak_replies):
            bc.addWidget(chk)
        shortcut_row = QHBoxLayout()
        shortcut_btn = QPushButton("Create Desktop Shortcut")
        shortcut_btn.clicked.connect(self._on_create_shortcut)
        self._shortcut_status = QLabel("")
        self._shortcut_status.setStyleSheet("font-size: 11px; color: #6B7280;")
        shortcut_row.addWidget(shortcut_btn)
        shortcut_row.addWidget(self._shortcut_status, 1)
        bc.addLayout(shortcut_row)
        lay.addWidget(bg_card)

        # Custom instructions
        lay.addWidget(_section("Custom Instructions"))
        self._custom_instr = QPlainTextEdit()
        self._custom_instr.setPlaceholderText("Optional: e.g. 'Always prefer VS Code over Notepad' or 'Be ultra brief.'")
        self._custom_instr.setFixedHeight(68)
        lay.addWidget(self._custom_instr)

        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)

        # Bottom Save/Back bar
        bar = QHBoxLayout()
        bar.setSpacing(8)
        back_btn = QPushButton("← Back")
        back_btn.clicked.connect(lambda: self._open_settings(False))
        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.clicked.connect(self._save_settings_from_ui)
        bar.addWidget(back_btn)
        bar.addStretch(1)
        bar.addWidget(save_btn)
        outer.addLayout(bar)

        return page

    # --- State & Config binding ---

    def _refresh_display_badge(self) -> None:
        mon = self.capturer.get_active_monitor()
        self._display_badge.setText(f"{mon.width}×{mon.height} · {self.cfg.speed_profile.upper()}")

    def _apply_config_to_ui(self) -> None:
        self.set_mode(self.cfg.mode, save=False)
        self._refresh_key_badge()
        mon = self.capturer.get_active_monitor()
        self._refresh_display_badge()

        # Reset provider drafts from persisted config
        self._draft_keys = {pid: self.cfg.saved_api_key(pid) for pid in PROVIDER_IDS}
        self._draft_base_urls = {pid: self.cfg.effective_base_url(pid) for pid in PROVIDER_IDS}
        self._draft_models = {pid: self.cfg.effective_agent_model(pid) for pid in PROVIDER_IDS}
        self._draft_provider = self.cfg.provider

        self._provider_combo.blockSignals(True)
        pidx = self._provider_combo.findData(self.cfg.provider)
        if pidx >= 0:
            self._provider_combo.setCurrentIndex(pidx)
        self._provider_combo.blockSignals(False)
        self._load_provider_fields(self.cfg.provider)

        self._voice_combo.setCurrentText(self.cfg.voice)
        tidx = self._tts_voice_combo.findData(self.cfg.tts_voice)
        if tidx >= 0:
            self._tts_voice_combo.setCurrentIndex(tidx)
        self._tts.set_voice(self.cfg.tts_voice, self.cfg.tts_rate)
        idx = self._monitor_combo.findData(self.cfg.monitor_index)
        if idx >= 0:
            self._monitor_combo.setCurrentIndex(idx)
        sidx = self._speed_combo.findData(self.cfg.speed_profile)
        if sidx >= 0:
            self._speed_combo.setCurrentIndex(sidx)
        fidx = self._safety_combo.findData(self.cfg.safety_level)
        if fidx >= 0:
            self._safety_combo.setCurrentIndex(fidx)
        self._fps_slider.setValue(int(round(self.cfg.live_fps * 10)))
        self._steps_spin.setValue(self.cfg.max_agent_steps)
        self._chk_override.setChecked(self.cfg.mouse_override_enabled)
        self._chk_smooth.setChecked(self.cfg.smooth_cursor)
        self._chk_ripples.setChecked(self.cfg.show_click_ripples)
        self._chk_exclude.setChecked(self.cfg.exclude_from_capture)
        self._chk_ontop.setChecked(self.cfg.always_on_top)
        self._chk_bg_start.setChecked(self.cfg.start_in_background)
        self._chk_startup.setChecked(is_startup_enabled())
        self._chk_speak_replies.setChecked(self.cfg.speak_replies)
        self._custom_instr.setPlainText(self.cfg.custom_instructions)

        self.controller.safety_level = self.cfg.safety_level
        self.set_mouse_override(self.cfg.mouse_override_enabled, save=False)
        self.controller.smooth_cursor = self.cfg.smooth_cursor
        self.controller.show_click_ripples = self.cfg.show_click_ripples
        self.overlay.set_exclude_from_capture(self.cfg.exclude_from_capture)
        self.overlay.set_monitor(mon)

    def _stash_provider_draft(self, pid: str) -> None:
        if pid not in PROVIDERS:
            return
        self._draft_keys[pid] = self._api_key_edit.text().strip()
        self._draft_base_urls[pid] = self._base_url_edit.text().strip()
        self._draft_models[pid] = self._agent_model_combo.currentText().strip()

    def _on_provider_changed(self, _index: int) -> None:
        new_pid = str(self._provider_combo.currentData() or "gemini")
        if new_pid == self._draft_provider:
            return
        self._stash_provider_draft(self._draft_provider)
        self._draft_provider = new_pid
        self._load_provider_fields(new_pid)

    def _load_provider_fields(self, pid: str) -> None:
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        self._provider_cap_lbl.setText(str(meta.get("capability_note", "")))
        self._base_url_widget.setVisible(bool(meta.get("show_base_url", False)))
        self._base_url_edit.setPlaceholderText(str(meta.get("default_base_url", "")))
        self._base_url_edit.setText(self._draft_base_urls.get(pid, self.cfg.effective_base_url(pid)))
        self._api_key_edit.setPlaceholderText(str(meta.get("key_placeholder", "Paste API key")))
        self._api_key_edit.setText(self._draft_keys.get(pid, self.cfg.saved_api_key(pid)))
        btn_lbl = "Test Key && Discover Models" if meta.get("needs_key", True) else "Test Endpoint && Discover Models"
        self._test_key_btn.setText(btn_lbl)
        if meta.get("needs_key", True):
            self._key_test_status.setText("Encrypted locally with Windows DPAPI.")
        else:
            self._key_test_status.setText("No API key required for local servers (key field is optional).")
        self._key_test_status.setStyleSheet("font-size: 11px; color: #6B7280;")

        if pid == "gemini":
            self._live_note_lbl.setText("")
            self._live_note_lbl.hide()
        elif self.cfg.effective_api_key("gemini") or self._draft_keys.get("gemini"):
            self._live_note_lbl.setText("Live Voice uses your saved Gemini key.")
            self._live_note_lbl.show()
        else:
            self._live_note_lbl.setText("Live Voice requires a Gemini API key (switch Provider → Google Gemini to add one).")
            self._live_note_lbl.show()

        self._populate_model_combos(pid)

    def _populate_model_combos(self, provider: str | None = None) -> None:
        pid = provider or self._draft_provider or self.cfg.provider
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        current_model = self._draft_models.get(pid, self.cfg.effective_agent_model(pid))
        discovered = list(self.cfg.provider_discovered_models.get(pid) or [])
        if pid == "gemini" and not discovered:
            discovered = list(self.cfg.discovered_agent_models)

        defaults_by_provider = {
            "gemini": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-helium"],
            "openai": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
            "anthropic": ["claude-sonnet-4-20250514", "claude-3-5-haiku-20241022"],
            "openrouter": ["openai/gpt-4o-mini", "anthropic/claude-sonnet-4", "google/gemini-2.5-flash"],
            "groq": ["meta-llama/llama-4-scout-17b-16e-instruct", "meta-llama/llama-4-maverick-17b-128e-instruct"],
            "ollama": ["qwen2.5vl", "llama3.2-vision", "llava"],
            "custom": [],
        }

        self._agent_model_combo.blockSignals(True)
        self._live_model_combo.blockSignals(True)
        self._agent_model_combo.clear()
        self._live_model_combo.clear()

        agent_items = list(dict.fromkeys(
            [current_model, str(meta.get("default_model", ""))] + discovered + defaults_by_provider.get(pid, [])
        ))
        live_items = list(dict.fromkeys(
            [self.cfg.live_model] + self.cfg.discovered_live_models + ["gemini-live-1", "gemini-4-live"]
        ))
        self._agent_model_combo.addItems([x for x in agent_items if x])
        self._live_model_combo.addItems([x for x in live_items if x])
        self._agent_model_combo.setCurrentText(current_model)
        self._live_model_combo.setCurrentText(self.cfg.live_model)
        self._agent_model_combo.blockSignals(False)
        self._live_model_combo.blockSignals(False)

    def _refresh_key_badge(self) -> None:
        pid = self.cfg.provider
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        short = str(meta.get("short", pid))
        if not meta.get("needs_key", True):
            self._key_badge.setText(f"● {short} · local")
            self._key_badge.setStyleSheet(
                "background: #ECFDF5; border: 1px solid #A7F3D0;"
                "border-radius: 6px; padding: 2px 8px; color: #065F46; font-size: 11px; font-weight: 600;"
            )
            if self._live_state == "off":
                self._set_orb_state("idle")
            return

        key = self.cfg.effective_api_key(pid)
        if key:
            src = self.cfg.api_key_source(pid)
            src_short = "enc" if (src == "encrypted" and pid != "gemini") else src
            prefix = f"{short} · " if pid != "gemini" else ""
            self._key_badge.setText(f"● {prefix}{mask_api_key(key)} · {src_short}")
            self._key_badge.setStyleSheet(
                "background: #ECFDF5; border: 1px solid #A7F3D0;"
                "border-radius: 6px; padding: 2px 8px; color: #065F46; font-size: 11px; font-weight: 600;"
            )
            if self._live_state == "off":
                self._set_orb_state("idle")
        else:
            self._key_badge.setText(f"● Add {short} key")
            self._key_badge.setStyleSheet(
                "background: #FFFBEB; border: 1px solid #FCD34D;"
                "border-radius: 6px; padding: 2px 8px; color: #92400E; font-size: 11px; font-weight: 600;"
            )
            self._set_orb_state("nokey")

    def _position_initial(self) -> None:
        screen = QApplication.primaryScreen()
        if screen:
            geo = screen.availableGeometry()
            w = max(self.width(), self.minimumSizeHint().width())
            x = geo.right() - w - 20
            y = geo.top() + 24
            self.move(max(geo.left() + 10, x), max(geo.top() + 10, y))

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if not getattr(self, "_positioned", True):
            self._positioned = True
            self._position_initial()
        set_window_exclude_from_capture(int(self.winId()), self.cfg.exclude_from_capture)

    # --- Tray & Hotkeys ---

    def _init_tray(self) -> None:
        self._tray = QSystemTrayIcon(_make_tray_icon(), self)
        self._tray.setToolTip("Skyglass — Background AI PC Companion (Ctrl+Space)")
        menu = QMenu()

        act_show = QAction("Open Pop-up HUD  (Ctrl+Space)", self)
        f = act_show.font()
        f.setBold(True)
        act_show.setFont(f)
        act_show.triggered.connect(self.popup_hud)

        act_pill = QAction("Floating Pill", self)
        act_pill.triggered.connect(lambda: self.set_expanded(False))

        act_voice = QAction("Voice Command  (Ctrl+Alt+V)", self)
        act_voice.triggered.connect(self.toggle_voice_command)

        act_live = QAction("Live Voice Mode  (Ctrl+Alt+L)", self)
        act_live.triggered.connect(self.start_live_popup)

        for a in (act_show, act_pill, act_voice, act_live):
            menu.addAction(a)

        mode_menu = menu.addMenu("Mode")
        for key, label in (("do", "Do (Full PC Control)"), ("guide", "Guide (Draw Only)"), ("ask", "Ask (Read-Only)")):
            ma = QAction(label, self)
            ma.triggered.connect(lambda _=False, m=key: self.set_mode(m))
            mode_menu.addAction(ma)

        menu.addSeparator()
        self._act_mouse_override = QAction("Mouse override (pause on move)", self)
        self._act_mouse_override.setCheckable(True)
        self._act_mouse_override.setChecked(self.cfg.mouse_override_enabled)
        self._act_mouse_override.triggered.connect(lambda checked: self.set_mouse_override(checked, save=True))
        menu.addAction(self._act_mouse_override)

        self._act_startup = QAction("Start with Windows", self)
        self._act_startup.setCheckable(True)
        self._act_startup.setChecked(is_startup_enabled())
        self._act_startup.triggered.connect(self._on_tray_toggle_startup)
        menu.addAction(self._act_startup)

        act_clear = QAction("Clear On-Screen Marks", self)
        act_clear.triggered.connect(self.overlay.clear_all)
        act_stop = QAction("Emergency Stop  (Ctrl+Alt+Shift+X)", self)
        act_stop.triggered.connect(self.stop_all)
        act_quit = QAction("Quit Skyglass", self)
        act_quit.triggered.connect(self._quit_app)
        menu.addAction(act_clear)
        menu.addAction(act_stop)
        menu.addSeparator()
        menu.addAction(act_quit)

        self._tray.setContextMenu(menu)
        self._tray.activated.connect(self._on_tray_activated)
        self._tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.toggle_visibility()

    def _on_tray_toggle_startup(self, checked: bool) -> None:
        ok, msg = set_startup_enabled(checked)
        self._chk_startup.setChecked(is_startup_enabled())
        self._act_startup.setChecked(is_startup_enabled())
        if self._tray:
            self._tray.showMessage("Skyglass", msg, QSystemTrayIcon.MessageIcon.Information, 2500)

    def _on_create_shortcut(self) -> None:
        ok, msg = create_desktop_shortcut()
        self._shortcut_status.setText(msg)
        self._shortcut_status.setStyleSheet(f"font-size: 11px; color: {'#065F46' if ok else '#BE123C'};")

    def notify_background(self) -> None:
        self.hide()
        if self._tray:
            self._tray.showMessage(
                "Skyglass is running in the background",
                "Ctrl+Space: Pop-up HUD · Ctrl+Alt+V: Speak · Ctrl+Alt+L: Live Voice",
                QSystemTrayIcon.MessageIcon.Information,
                3500,
            )

    def _init_hotkeys(self) -> None:
        if pynput_kb is None:
            return
        try:
            self._hotkey_listener = pynput_kb.GlobalHotKeys(
                {
                    "<ctrl>+<space>": lambda: self.bridge.hotkey_toggle_hud.emit(),
                    "<ctrl>+<alt>+v": lambda: self.bridge.hotkey_voice_cmd.emit(),
                    "<ctrl>+<alt>+l": lambda: self.bridge.hotkey_toggle_live.emit(),
                    "<ctrl>+<alt>+<shift>+x": lambda: self.bridge.hotkey_emergency_stop.emit(),
                }
            )
            self._hotkey_listener.daemon = True
            self._hotkey_listener.start()
        except Exception:
            self._hotkey_listener = None

    # --- Actions & Interactions ---

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        if expanded:
            self._view_stack.setCurrentIndex(1)
            self.resize(498, 628)
        else:
            self._view_stack.setCurrentIndex(0)
            self.resize(498, 66)
        self.show()
        self.raise_()

    def popup_hud(self) -> None:
        """Pop Skyglass up over the active app and focus the command input."""
        self.set_expanded(True)
        self._open_settings(False)
        self.show()
        self.raise_()
        self.activateWindow()
        self._prompt_input.setFocus()

    def start_live_popup(self) -> None:
        """Toggle Live Voice mode; pops up the sleek floating pill if currently hidden."""
        if not self.isVisible():
            self.set_expanded(False)
        self.toggle_live()

    def toggle_visibility(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.popup_hud()

    def _toggle_settings(self) -> None:
        self._open_settings(self._inner_stack.currentIndex() != 1)

    def _open_settings(self, show: bool) -> None:
        self._inner_stack.setCurrentIndex(1 if show else 0)
        self._settings_btn.setStyleSheet(
            "color: #1D4ED8; background: #EFF6FF; border-radius: 6px;" if show else ""
        )

    def set_mouse_override(self, enabled: bool, save: bool = True) -> None:
        enabled = bool(enabled)
        self.cfg.mouse_override_enabled = enabled
        self.controller.mouse_override_enabled = enabled
        if save:
            self.cfg.mouse_override_opt_in = enabled
        self._mouse_override_btn.blockSignals(True)
        self._mouse_override_btn.setChecked(enabled)
        self._mouse_override_btn.setText("Mouse override: On" if enabled else "Mouse override: Off")
        self._mouse_override_btn.setStyleSheet(
            "background: #EFF6FF; border: 1px solid #BFDBFE; border-radius: 6px; padding: 2px 7px; color: #1D4ED8; font-size: 10.5px; font-weight: 600;"
            if enabled
            else "background: #F3F4F6; border: 1px solid #D1D5DB; border-radius: 6px; padding: 2px 7px; color: #4B5563; font-size: 10.5px; font-weight: 500;"
        )
        self._mouse_override_btn.blockSignals(False)
        if hasattr(self, "_chk_override"):
            self._chk_override.setChecked(enabled)
        if hasattr(self, "_act_mouse_override"):
            self._act_mouse_override.setChecked(enabled)
        if save:
            self.cfg.save()

    def set_mode(self, mode: str, save: bool = True) -> None:
        if mode not in ("do", "guide", "ask"):
            mode = "do"
        self.cfg.mode = mode
        self.controller.mode = mode
        _active_mode_css = {
            "do": "background: #EFF6FF; color: #1D4ED8; font-weight: 600; border: 1px solid #BFDBFE; border-radius: 6px; padding: 3px 10px; font-size: 12px;",
            "guide": "background: #ECFDF5; color: #065F46; font-weight: 600; border: 1px solid #A7F3D0; border-radius: 6px; padding: 3px 10px; font-size: 12px;",
            "ask": "background: #FFFFFF; color: #111827; font-weight: 600; border: 1px solid #9CA3AF; border-radius: 6px; padding: 3px 10px; font-size: 12px;",
        }
        for key, btn in self._mode_buttons.items():
            if key == mode:
                btn.setProperty("active", "true")
                btn.setStyleSheet(_active_mode_css[key])
            else:
                btn.setProperty("active", "false")
                btn.setStyleSheet("")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        badge_styles = {
            "do": "background: #EFF6FF; color: #1D4ED8; border: 1px solid #BFDBFE;",
            "guide": "background: #ECFDF5; color: #065F46; border: 1px solid #A7F3D0;",
            "ask": "background: #F3F4F6; color: #374151; border: 1px solid #D1D5DB;",
        }
        self._pill_mode.setText(mode.upper())
        self._pill_mode.setStyleSheet(
            badge_styles[mode] + "border-radius: 6px; padding: 2px 7px; font-size: 10px; font-weight: 700;"
        )
        if save:
            self.cfg.save()

    def _ensure_provider_ready(self, *, for_voice: bool = False) -> bool:
        pid = self.cfg.provider
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        if not self.cfg.is_provider_ready(pid):
            if meta.get("needs_key", True):
                self._set_status(f"Add your {meta['short']} API key first", "nokey")
            else:
                self._set_status(f"Enter a Base URL for {meta['short']} first", "nokey")
            self.set_expanded(True)
            self._open_settings(True)
            return False
        if for_voice and not meta.get("supports_stt", False):
            msg = (
                f"{meta['label']} has no built-in speech-to-text endpoint. "
                "Type your command, or switch to Google Gemini, OpenAI, or Groq for Quick Voice Command."
            )
            self._set_status("Quick Voice needs Gemini, OpenAI, or Groq", "error")
            self._add_feed_card("error", msg, accent="#BE123C")
            self.set_expanded(True)
            self._open_settings(False)
            return False
        return True

    def _create_agent_engine(self) -> Any:
        pid = self.cfg.provider
        key = self.cfg.effective_api_key(pid)
        model = self.cfg.effective_agent_model(pid)
        base_url = self.cfg.effective_base_url(pid)
        common = dict(
            capturer=self.capturer,
            controller=self.controller,
            emit=lambda ev: self.bridge.engine_event.emit(ev),
            mode=self.cfg.mode,
            speed_profile=self.cfg.speed_profile,
            max_steps=self.cfg.max_agent_steps,
            agent_frame_width=self.cfg.agent_frame_width,
            jpeg_quality=self.cfg.jpeg_quality,
            custom_instructions=self.cfg.custom_instructions,
        )
        if pid == "gemini":
            return AgentEngine(
                api_key=key,
                model=model,
                client=self._get_warm_client(key),
                **common,
            )
        if pid == "anthropic":
            return AnthropicEngine(
                provider=pid,
                api_key=key,
                model=model,
                base_url=base_url,
                **common,
            )
        return OpenAICompatEngine(
            provider=pid,
            api_key=key,
            model=model,
            base_url=base_url,
            **common,
        )

    def _run_quick_prompt(self, text: str, mode_hint: str) -> None:
        # Switch visibly to the chip's mode without permanently overwriting the saved default.
        self.set_mode(mode_hint, save=False)
        self._prompt_input.setText(text)
        self._on_submit_text()

    def _get_warm_client(self, api_key: str) -> Any:
        if self._cached_client is None or self._cached_client_key != api_key:
            self._cached_client = genai.Client(api_key=api_key)
            self._cached_client_key = api_key
        return self._cached_client

    def _get_warm_live_client(self, api_key: str) -> Any:
        if self._cached_live_client is None or self._cached_live_client_key != api_key:
            self._cached_live_client = genai.Client(
                api_key=api_key,
                http_options={"api_version": "v1beta"},
            )
            self._cached_live_client_key = api_key
        return self._cached_live_client

    def _on_submit_text(self) -> None:
        text = self._prompt_input.text().strip()
        if not text:
            return
        if not self._ensure_provider_ready():
            return
        self._prompt_input.push_history(text)
        self._prompt_input.clear()
        self._tts.stop()

        if self._live_engine and self._live_engine.running:
            self._live_engine.send_text(text)
            return

        if self._agent_engine and self._agent_engine.running:
            self._set_status("Busy — click Stop to interrupt", "working")
            return

        self._set_running_ui(True, live=False)
        self.overlay.set_active_border("#2563EB" if self.cfg.show_click_ripples else "")
        self._agent_engine = self._create_agent_engine()
        self._agent_engine.start(text)

    def toggle_voice_command(self) -> None:
        """Start/stop one-shot spoken command (Ctrl+Alt+V) with auto-silence submit."""
        if self._recorder.recording:
            self._recorder.stop(submit=True)
            self._set_voice_btn_active(False)
            self._set_status("Processing voice…", "working")
            return
        if not self._ensure_provider_ready(for_voice=True):
            return
        if self._live_engine and self._live_engine.running:
            self._live_engine.stop()
        if self._agent_engine and self._agent_engine.running:
            self._agent_engine.stop()
        self._tts.stop()
        if not self.isVisible():
            self.set_expanded(False)
        ok, err = self._recorder.start()
        if not ok:
            self._set_status(err, "error")
            self._add_feed_card("error", err, accent="#BE123C")
            return
        self._set_voice_btn_active(True)
        self._mic_bar.show()
        self._stop_btn.show()
        self._pill_stop_btn.show()
        self._set_status("Listening… speak now", "working")

    def _set_voice_btn_active(self, active: bool) -> None:
        for btn in (self._speak_btn, self._pill_voice_btn):
            btn.setProperty("active", "true" if active else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._speak_btn.setText("■ Stop Rec" if active else "● Speak")
        self._pill_voice_btn.setText("Send" if active else "Speak")

    def _on_voice_level(self, lvl: float) -> None:
        self._mic_bar.set_level(lvl)
        self._orb.set_level(lvl)
        self._pill_orb.set_level(lvl)

    def _on_voice_error(self, msg: str) -> None:
        self._set_voice_btn_active(False)
        self._mic_bar.hide()
        self._stop_btn.hide()
        self._pill_stop_btn.hide()
        self._set_status(msg, "idle")

    def _on_voice_wav_ready(self, wav_bytes: bytes) -> None:
        self._set_voice_btn_active(False)
        if not self._ensure_provider_ready(for_voice=True):
            return
        self._set_running_ui(True, live=False)
        self.overlay.set_active_border("#2563EB" if self.cfg.show_click_ripples else "")
        self._agent_engine = self._create_agent_engine()
        self._agent_engine.start("", audio_wav=wav_bytes)

    def toggle_live(self) -> None:
        if self._live_engine and self._live_engine.running:
            self.stop_all()
            return
        gem_key = self.cfg.effective_api_key("gemini")
        if not gem_key:
            msg = (
                "Live Voice streaming requires a Google Gemini API key (Gemini Live API). "
                "Open Settings → Google Gemini to save one alongside your current provider, "
                "or use Speak (Gemini, OpenAI, or Groq)."
            )
            self._set_status("Live Voice needs a Gemini API key", "nokey")
            self._add_feed_card("system", msg, accent="#D97706")
            self.set_expanded(True)
            self._open_settings(False)
            return
        if self._agent_engine and self._agent_engine.running:
            self._agent_engine.stop()
        self._set_running_ui(True, live=True)
        self.overlay.set_active_border("#059669" if self.cfg.show_click_ripples else "")
        self._live_engine = LiveEngine(
            api_key=gem_key,
            model=self.cfg.live_model,
            voice=self.cfg.voice,
            capturer=self.capturer,
            controller=self.controller,
            emit=lambda ev: self.bridge.engine_event.emit(ev),
            mode=self.cfg.mode,
            live_fps=self.cfg.live_fps,
            max_frame_width=self.cfg.max_frame_width,
            jpeg_quality=self.cfg.jpeg_quality,
            custom_instructions=self.cfg.custom_instructions,
            client=self._get_warm_live_client(gem_key),
        )
        self._live_engine.start()

    def _on_mute_toggled(self, muted: bool) -> None:
        if self._live_engine:
            self._live_engine.set_muted(muted)
        self._mute_btn.setText("Unmute" if muted else "Mute")

    def stop_all(self) -> None:
        self.controller.request_stop()
        self._tts.stop()
        if self._recorder.recording:
            self._recorder.stop(submit=False)
        self._set_voice_btn_active(False)
        if self._agent_engine:
            self._agent_engine.stop()
        if self._live_engine:
            self._live_engine.stop()
        if self._confirm_bar.isVisible():
            self._resolve_confirmation(False)
        self.overlay.set_active_border("")
        self._set_running_ui(False, live=False)
        self._set_status("Stopped", "idle")

    def _set_running_ui(self, running: bool, live: bool) -> None:
        self._stop_btn.setVisible(running)
        self._pill_stop_btn.setVisible(running)
        self._send_btn.setVisible(not running or live)
        self._mute_btn.setVisible(live and running)
        self._mic_bar.setVisible(live and running)
        if not live:
            self._mute_btn.setChecked(False)
            self._mic_bar.set_level(0.0)
        for btn in (self._live_btn, self._pill_live_btn):
            btn.setProperty("active", "true" if (live and running) else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._live_btn.setText("■ End Live" if (live and running) else "● Live")
        self._pill_live_btn.setText("End" if (live and running) else "Live")
        self._set_orb_state("live" if (live and running) else ("working" if running else ("idle" if self.cfg.is_provider_ready() else "nokey")))

    def _set_orb_state(self, state: str) -> None:
        self._orb.set_state(state)
        self._pill_orb.set_state(state)

    def _set_status(self, text: str, orb_state: str | None = None) -> None:
        short = text if len(text) <= 44 else text[:41] + "…"
        self._status_lbl.setText(short)
        pill_txt = text if len(text) <= 29 else text[:26] + "…"
        self._pill_status.setText(pill_txt)
        if orb_state:
            self._set_orb_state(orb_state)

    # --- Settings save & key discovery ---

    def _on_test_key(self) -> None:
        pid = self._draft_provider
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        self._stash_provider_draft(pid)
        key = self._draft_keys.get(pid, "") or self.cfg.effective_api_key(pid)
        base_url = self._draft_base_urls.get(pid, "") or self.cfg.effective_base_url(pid)
        self._test_key_btn.setEnabled(False)
        self._test_key_btn.setText("Testing…")
        self._key_test_status.setText(f"Connecting to {meta['label']} and listing models…")
        self._key_test_status.setStyleSheet("font-size: 11px; color: #1D4ED8;")

        def _worker() -> None:
            ok, msg, agents, lives = discover_provider_models(pid, key, base_url)
            self.bridge.models_discovered.emit(pid, ok, msg, agents, lives)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_models_discovered(self, pid: str, ok: bool, msg: str, agents: list, lives: list) -> None:
        cur_meta = PROVIDERS.get(self._draft_provider, PROVIDERS["gemini"])
        self._test_key_btn.setEnabled(True)
        self._test_key_btn.setText(
            "Test Key && Discover Models" if cur_meta.get("needs_key", True) else "Test Endpoint && Discover Models"
        )
        if pid == self._draft_provider:
            self._key_test_status.setText(msg)
            self._key_test_status.setStyleSheet(
                f"font-size: 11px; color: {'#065F46' if ok else '#BE123C'};"
            )
        if ok:
            draft_k = self._draft_keys.get(pid, "").strip()
            if draft_k:
                self.cfg.set_provider_key(pid, draft_k)
            draft_u = self._draft_base_urls.get(pid, "").strip()
            if draft_u:
                self.cfg.provider_base_urls[pid] = draft_u.rstrip("/")
            self.cfg.set_provider_discovered_models(pid, list(agents))
            if agents:
                cur_m = self._draft_models.get(pid) or self.cfg.effective_agent_model(pid)
                if cur_m not in agents:
                    self._draft_models[pid] = agents[0]
                    self.cfg.set_provider_model(pid, agents[0])
            if pid == "gemini" and lives:
                self.cfg.discovered_live_models = list(lives)
                if self.cfg.live_model not in lives:
                    self.cfg.live_model = lives[0]
            self.cfg.save()
            if pid == self._draft_provider:
                self._populate_model_combos(pid)
            self._refresh_key_badge()

    def _save_settings_from_ui(self) -> None:
        pid = self._draft_provider if self._draft_provider in PROVIDERS else "gemini"
        self._stash_provider_draft(pid)
        self.cfg.provider = pid
        for p_id in PROVIDER_IDS:
            if p_id in self._draft_keys:
                self.cfg.set_provider_key(p_id, self._draft_keys[p_id])
            if p_id in self._draft_base_urls:
                val = self._draft_base_urls[p_id].strip().rstrip("/")
                if val and val != str(PROVIDERS[p_id].get("default_base_url", "")).rstrip("/"):
                    self.cfg.provider_base_urls[p_id] = val
                elif val == str(PROVIDERS[p_id].get("default_base_url", "")).rstrip("/"):
                    self.cfg.provider_base_urls.pop(p_id, None)
            if p_id in self._draft_models and self._draft_models[p_id]:
                self.cfg.set_provider_model(p_id, self._draft_models[p_id])

        self.cfg.live_model = self._live_model_combo.currentText().strip() or self.cfg.live_model
        self.cfg.voice = self._voice_combo.currentText()
        tts_v = self._tts_voice_combo.currentData()
        if tts_v:
            self.cfg.tts_voice = str(tts_v)
            self._tts.set_voice(self.cfg.tts_voice, self.cfg.tts_rate)
        mon_idx = self._monitor_combo.currentData()
        if mon_idx is not None:
            self.cfg.monitor_index = int(mon_idx)
        speed = self._speed_combo.currentData()
        if speed:
            self.cfg.speed_profile = str(speed)
            aw, lw, q = profile_capture_params(self.cfg.speed_profile)
            self.cfg.agent_frame_width = aw
            self.cfg.max_frame_width = lw
            self.cfg.jpeg_quality = q
        safety = self._safety_combo.currentData()
        if safety:
            self.cfg.safety_level = str(safety)
        self.cfg.live_fps = self._fps_slider.value() / 10.0
        self.cfg.max_agent_steps = self._steps_spin.value()
        self.cfg.mouse_override_enabled = self._chk_override.isChecked()
        self.cfg.mouse_override_opt_in = self._chk_override.isChecked()
        self.cfg.smooth_cursor = self._chk_smooth.isChecked()
        self.cfg.show_click_ripples = self._chk_ripples.isChecked()
        self.cfg.exclude_from_capture = self._chk_exclude.isChecked()
        prev_ontop = self.cfg.always_on_top
        self.cfg.always_on_top = self._chk_ontop.isChecked()
        self.cfg.start_in_background = self._chk_bg_start.isChecked()
        self.cfg.speak_replies = self._chk_speak_replies.isChecked()
        self.cfg.custom_instructions = self._custom_instr.toPlainText().strip()
        self.cfg.save()

        want_startup = self._chk_startup.isChecked()
        if want_startup != is_startup_enabled():
            set_startup_enabled(want_startup)
        if hasattr(self, "_act_startup"):
            self._act_startup.setChecked(is_startup_enabled())

        self.capturer.monitor_index = self.cfg.monitor_index
        self.capturer.max_width = self.cfg.max_frame_width
        self.capturer.quality = self.cfg.jpeg_quality
        mon = get_monitor(self.cfg.monitor_index)
        self.overlay.set_monitor(mon)
        self.overlay.set_exclude_from_capture(self.cfg.exclude_from_capture)
        set_window_exclude_from_capture(int(self.winId()), self.cfg.exclude_from_capture)
        self._refresh_display_badge()

        self.controller.safety_level = self.cfg.safety_level
        self.set_mouse_override(self.cfg.mouse_override_enabled, save=False)
        self.controller.smooth_cursor = self.cfg.smooth_cursor
        self.controller.show_click_ripples = self.cfg.show_click_ripples
        self._refresh_key_badge()
        self._set_status("Settings saved")
        self._open_settings(False)

        if prev_ontop != self.cfg.always_on_top:
            self._init_window_flags()
            self.show()

    # --- Safety Confirmation Gate ---

    def _request_confirmation_from_worker(self, tool_name: str, reason: str, args: dict[str, Any]) -> bool:
        self._confirm_event.clear()
        self._confirm_result = False
        self.bridge.confirm_request.emit(tool_name, reason, args)
        while not self._confirm_event.wait(0.1):
            if self.controller.stopped:
                return False
        return self._confirm_result

    def _show_confirm_bar(self, tool_name: str, reason: str, args: dict[str, Any]) -> None:
        self._confirm_title.setText(f"⚠ Confirm: {reason}")
        if tool_name == "run_powershell":
            preview = str(args.get("command", ""))
        elif tool_name == "write_file":
            preview = f"Path: {args.get('path', '')}"
        else:
            preview = str(args)
        if len(preview) > 260:
            preview = preview[:257] + "…"
        self._confirm_detail.setText(preview)
        self._confirm_bar.show()
        self._set_orb_state("confirm")
        self._set_status("Waiting for your approval", "confirm")
        self.set_expanded(True)
        self._open_settings(False)

    def _always_allow_and_approve(self) -> None:
        self.cfg.safety_level = "off"
        self.controller.safety_level = "off"
        sidx = self._safety_combo.findData("off")
        if sidx >= 0:
            self._safety_combo.setCurrentIndex(sidx)
        self.cfg.save()
        self._resolve_confirmation(True)

    def _resolve_confirmation(self, approved: bool) -> None:
        self._confirm_result = approved
        self._confirm_bar.hide()
        self._confirm_event.set()
        if approved:
            self._set_status("Running approved action…", "live" if self._live_state == "live" else "working")
        else:
            self._set_status("Action denied", "idle")

    # --- Engine Events & Feed Rendering ---

    def _on_engine_event(self, ev: EngineEvent) -> None:
        if ev.kind == "mic_level":
            lvl = float(ev.meta.get("level", 0.0))
            self._mic_bar.set_level(lvl)
            self._orb.set_level(lvl)
            self._pill_orb.set_level(lvl)
            return

        if ev.kind == "live_state":
            self._live_state = ev.text
            if ev.text == "off":
                self.overlay.set_active_border("")
                self._set_running_ui(False, live=False)
            elif ev.text == "live":
                self._set_running_ui(True, live=True)
            return

        if ev.kind == "status":
            self._set_status(ev.text)
            if "Paused:" in ev.text or "Emergency failsafe" in ev.text:
                self._add_feed_card("system", ev.text, accent="#D97706")
                self.overlay.set_active_border("")
                self._set_running_ui(False, live=False)
            return

        if ev.kind == "user":
            self._add_feed_card("user", ev.text)
        elif ev.kind == "assistant":
            self._add_feed_card("assistant", ev.text)
        elif ev.kind == "action":
            ok = bool(ev.meta.get("ok", True))
            tool = str(ev.meta.get("tool", ""))
            ms = ev.meta.get("ms")
            self._add_action_chip(tool, ev.text, ok, ms=float(ms) if ms is not None else None)
        elif ev.kind == "ask":
            self._add_feed_card("assistant", ev.text, accent="#D97706")
            self.overlay.set_active_border("")
            self._set_running_ui(False, live=False)
            self._set_status("Needs your input", "confirm")
        elif ev.kind == "done":
            ms = ev.meta.get("ms")
            tag_extra = f" · {format_ms(float(ms))}" if ms is not None else ""
            self._add_feed_card("done", ev.text, accent="#047857", tag_suffix=tag_extra)
            self.overlay.set_active_border("")
            self._set_running_ui(False, live=False)
            self._set_status(f"Done{tag_extra}", "idle")
            speak_txt = str(ev.meta.get("speak", "") or "").strip()
            if speak_txt and self.cfg.speak_replies:
                self._tts.speak(speak_txt)
        elif ev.kind == "error":
            self._add_feed_card("error", ev.text, accent="#BE123C")
            self.overlay.set_active_border("")
            self._set_running_ui(False, live=False)
            self._set_status("Error — check message", "error")

    def _hide_empty_state(self) -> None:
        if self._empty_state.isVisible():
            self._empty_state.hide()

    def _clear_feed(self) -> None:
        # Remove all feed cards except the welcome empty state & trailing stretch
        for i in range(self._feed_layout.count() - 2, -1, -1):
            item = self._feed_layout.itemAt(i)
            w = item.widget() if item else None
            if w is not None and w is not self._empty_state:
                self._feed_layout.takeAt(i)
                w.deleteLater()
        self._empty_state.show()
        self._set_status("Ready", "idle")

    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(
            20,
            lambda: self._scroll.verticalScrollBar().setValue(self._scroll.verticalScrollBar().maximum()),
        )

    def _add_feed_card(self, role: str, text: str, accent: str | None = None, tag_suffix: str = "") -> None:
        text = (text or "").strip()
        if not text:
            return
        self._hide_empty_state()
        card = QFrame()
        if role == "user":
            card.setStyleSheet(
                "background: #EFF6FF; border: 1px solid #BFDBFE; border-radius: 9px;"
            )
            tag_color = "#1D4ED8"
            tag = "YOU"
        elif role == "done":
            card.setStyleSheet(
                "background: #ECFDF5; border: 1px solid #A7F3D0; border-radius: 9px;"
            )
            tag_color = "#065F46"
            tag = f"DONE{tag_suffix}"
        elif role == "error":
            card.setStyleSheet(
                "background: #FFF1F2; border: 1px solid #FECDD3; border-radius: 9px;"
            )
            tag_color = "#BE123C"
            tag = "ERROR"
        else:
            border = accent or "#E5E7EB"
            card.setStyleSheet(
                f"background: #FFFFFF; border: 1px solid #E5E7EB; border-left: 3px solid {border}; border-radius: 9px;"
            )
            tag_color = accent or "#4B5563"
            tag = "SKYGLASS" if role == "assistant" else "STATUS"

        cl = QVBoxLayout(card)
        cl.setContentsMargins(11, 8, 11, 9)
        cl.setSpacing(2)
        tl = QLabel(tag)
        tl.setStyleSheet(f"border: none; background: transparent; font-size: 9.5px; font-weight: 700; color: {tag_color}; letter-spacing: 0.6px;")
        body = QLabel(text)
        body.setWordWrap(True)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.setStyleSheet("border: none; background: transparent; font-size: 12.5px; color: #111827;")
        cl.addWidget(tl)
        cl.addWidget(body)

        self._feed_layout.insertWidget(self._feed_layout.count() - 1, card)
        self._scroll_to_bottom()

    def _add_action_chip(self, tool: str, label: str, ok: bool, ms: float | None = None) -> None:
        self._hide_empty_state()
        chip = QFrame()
        dot = "#059669" if ok else "#BE123C"
        chip.setStyleSheet(
            "background: #FFFFFF; border: 1px solid #E5E7EB; border-radius: 7px;"
        )
        hl = QHBoxLayout(chip)
        hl.setContentsMargins(9, 5, 9, 5)
        hl.setSpacing(7)
        d = QLabel("●")
        d.setStyleSheet(f"border: none; background: transparent; color: {dot}; font-size: 8px;")
        t = QLabel(label)
        t.setWordWrap(True)
        t.setStyleSheet("border: none; background: transparent; color: #1F2937; font-size: 11.5px; font-weight: 500;")
        meta_txt = f"{tool} · {format_ms(ms)}" if ms is not None else tool
        k = QLabel(meta_txt)
        k.setStyleSheet("border: none; background: transparent; color: #6B7280; font-size: 10px; font-family: 'Cascadia Mono','Consolas',monospace;")
        hl.addWidget(d)
        hl.addWidget(t, 1)
        hl.addWidget(k)
        self._feed_layout.insertWidget(self._feed_layout.count() - 1, chip)
        self._scroll_to_bottom()

    # --- Dragging & keyboard shortcuts ---

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        self._drag_offset = None

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            if (self._agent_engine and self._agent_engine.running) or (self._live_engine and self._live_engine.running):
                self.stop_all()
                return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self.stop_all()
        self.controller.close()
        self.overlay.close()
        if self._hotkey_listener:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
        super().closeEvent(event)

    def _quit_app(self) -> None:
        self.close()
        QApplication.quit()
