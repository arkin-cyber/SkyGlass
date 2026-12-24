"""Full-screen click-through transparent annotation & ripple overlay (crisp drafting style)."""
from __future__ import annotations

import ctypes
import math
import os
import time
from dataclasses import dataclass, field

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSlot
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from skyglass.capture import MonitorInfo, set_window_exclude_from_capture


GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080

DEFAULT_ACCENT = "#2563EB"
DEFAULT_SECONDARY = "#059669"


@dataclass
class _Annotation:
    kind: str  # "box" | "point" | "ripple" | "arrow"
    x1: float  # normalized 0..1000
    y1: float
    x2: float = 0.0
    y2: float = 0.0
    label: str = ""
    color: str = DEFAULT_ACCENT
    created_at: float = field(default_factory=time.monotonic)
    duration: float = 6.0


def _apply_win32_click_through(hwnd: int) -> None:
    if os.name != "nt" or not hwnd:
        return
    try:
        user32 = ctypes.windll.user32
        ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex_style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style)
    except Exception:
        pass


class DesktopOverlay(QWidget):
    """Transparent click-through overlay that draws crisp, restrained drafting marks & click rings."""

    def __init__(self, monitor: MonitorInfo, exclude_from_capture: bool = True) -> None:
        super().__init__(None)
        self._monitor = monitor
        self._exclude_from_capture = exclude_from_capture
        self._items: list[_Annotation] = []
        self._status_border_color: QColor | None = None
        self._status_pulse: float = 0.0

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

        self.set_monitor(monitor)

    def set_monitor(self, monitor: MonitorInfo) -> None:
        self._monitor = monitor
        dpr = max(1.0, self.devicePixelRatioF())
        self.setGeometry(
            int(round(monitor.left / dpr)),
            int(round(monitor.top / dpr)),
            int(round(monitor.width / dpr)),
            int(round(monitor.height / dpr)),
        )
        self.update()

    def set_exclude_from_capture(self, exclude: bool) -> None:
        self._exclude_from_capture = exclude
        if self.isVisible():
            set_window_exclude_from_capture(int(self.winId()), exclude)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        hwnd = int(self.winId())
        _apply_win32_click_through(hwnd)
        set_window_exclude_from_capture(hwnd, self._exclude_from_capture)

    def _ensure_active(self) -> None:
        if not self.isVisible():
            self.show()
            hwnd = int(self.winId())
            _apply_win32_click_through(hwnd)
            set_window_exclude_from_capture(hwnd, self._exclude_from_capture)
        if not self._timer.isActive():
            self._timer.start()

    @pyqtSlot(str)
    def set_active_border(self, color_hex: str) -> None:
        """Show a thin, clean perimeter line while Skyglass is actively listening or controlling."""
        if not color_hex:
            self._status_border_color = None
            if not self._items:
                self._timer.stop()
                self.hide()
            self.update()
            return
        self._status_border_color = QColor(color_hex)
        self._ensure_active()
        self.update()

    @pyqtSlot(float, float, float, float, str, str, float)
    def add_box(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        label: str = "",
        color: str = DEFAULT_ACCENT,
        duration: float = 7.0,
    ) -> None:
        self._items.append(_Annotation("box", x1, y1, x2, y2, label=label, color=color, duration=duration))
        self._ensure_active()
        self.update()

    @pyqtSlot(float, float, str, str, float)
    def add_point(
        self,
        x: float,
        y: float,
        label: str = "",
        color: str = DEFAULT_ACCENT,
        duration: float = 7.0,
    ) -> None:
        self._items.append(_Annotation("point", x, y, label=label, color=color, duration=duration))
        self._ensure_active()
        self.update()

    @pyqtSlot(float, float, float, float, str, str, float)
    def add_arrow(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        label: str = "",
        color: str = DEFAULT_SECONDARY,
        duration: float = 7.0,
    ) -> None:
        self._items.append(_Annotation("arrow", x1, y1, x2, y2, label=label, color=color, duration=duration))
        self._ensure_active()
        self.update()

    @pyqtSlot(float, float, str)
    def add_ripple(self, x: float, y: float, color: str = DEFAULT_ACCENT) -> None:
        self._items.append(_Annotation("ripple", x, y, color=color, duration=0.7))
        self._ensure_active()
        self.update()

    @pyqtSlot()
    def clear_all(self) -> None:
        self._items.clear()
        if self._status_border_color is None:
            self._timer.stop()
            self.hide()
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        self._status_pulse = (math.sin(now * 2.2) + 1.0) * 0.5
        self._items = [it for it in self._items if (now - it.created_at) < it.duration]
        if not self._items and self._status_border_color is None:
            self._timer.stop()
            self.hide()
            return
        self.update()

    def _norm_to_local(self, nx: float, ny: float) -> QPointF:
        w = max(1, self.width())
        h = max(1, self.height())
        return QPointF((max(0.0, min(1000.0, nx)) / 1000.0) * w, (max(0.0, min(1000.0, ny)) / 1000.0) * h)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        now = time.monotonic()

        # Subtle flat 2px perimeter indicator (no neon glow)
        if self._status_border_color is not None:
            base = QColor(self._status_border_color)
            base.setAlpha(int(110 + 40 * self._status_pulse))
            painter.setPen(QPen(base, 2.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0))

        for item in self._items:
            age = now - item.created_at
            remaining = max(0.0, item.duration - age)
            fade = min(1.0, remaining / 0.45) if item.kind != "ripple" else max(0.0, 1.0 - age / item.duration)
            color = QColor(item.color)

            if item.kind == "ripple":
                self._draw_ripple(painter, item, age / item.duration, color)
            elif item.kind == "box":
                self._draw_box(painter, item, fade, color)
            elif item.kind == "point":
                self._draw_point(painter, item, fade, now, color)
            elif item.kind == "arrow":
                self._draw_arrow(painter, item, fade, color)

        painter.end()

    def _draw_ripple(self, p: QPainter, item: _Annotation, t: float, color: QColor) -> None:
        pt = self._norm_to_local(item.x1, item.y1)
        ease = 1.0 - (1.0 - t) ** 3
        radius = 6.0 + ease * 34.0
        c = QColor(color)
        c.setAlpha(int(210 * (1.0 - t)))
        p.setPen(QPen(c, 2.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(pt, radius, radius)

    def _draw_box(self, p: QPainter, item: _Annotation, fade: float, color: QColor) -> None:
        a = self._norm_to_local(min(item.x1, item.x2), min(item.y1, item.y2))
        b = self._norm_to_local(max(item.x1, item.x2), max(item.y1, item.y2))
        rect = QRectF(a, b).adjusted(-3, -3, 3, 3)

        # Clean faint wash + crisp 2px drafting outline (zero blurry glow)
        fill = QColor(color)
        fill.setAlpha(int(18 * fade))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(rect, 6, 6)

        halo = QColor("#FFFFFF")
        halo.setAlpha(int(180 * fade))
        p.setPen(QPen(halo, 4.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 6, 6)

        edge = QColor(color)
        edge.setAlpha(int(240 * fade))
        p.setPen(QPen(edge, 2.0))
        p.drawRoundedRect(rect, 6, 6)

        if item.label:
            lx = rect.left()
            ly = rect.top() - 32 if rect.top() > 42 else rect.bottom() + 8
            self._draw_label_tag(p, QPointF(lx, ly), item.label, color, fade)

    def _draw_point(self, p: QPainter, item: _Annotation, fade: float, now: float, color: QColor) -> None:
        pt = self._norm_to_local(item.x1, item.y1)
        pulse = (math.sin(now * 4.5) + 1.0) * 0.5
        outer_r = 14.0 + 7.0 * pulse

        halo = QColor("#FFFFFF")
        halo.setAlpha(int(200 * fade))
        p.setPen(QPen(halo, 4.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(pt, outer_r, outer_r)

        ring = QColor(color)
        ring.setAlpha(int(240 * fade))
        p.setPen(QPen(ring, 2.0))
        p.drawEllipse(pt, outer_r, outer_r)

        dot = QColor(color)
        dot.setAlpha(int(250 * fade))
        p.setPen(QPen(halo, 2.0))
        p.setBrush(dot)
        p.drawEllipse(pt, 5.0, 5.0)

        if item.label:
            lx = pt.x() + outer_r + 14
            ly = max(12, pt.y() - 14)
            self._draw_label_tag(p, QPointF(lx, ly), item.label, color, fade)

    def _draw_arrow(self, p: QPainter, item: _Annotation, fade: float, color: QColor) -> None:
        p1 = self._norm_to_local(item.x1, item.y1)
        p2 = self._norm_to_local(item.x2, item.y2)
        dx, dy = p2.x() - p1.x(), p2.y() - p1.y()
        dist = max(1.0, math.hypot(dx, dy))
        angle = math.atan2(dy, dx)

        halo = QColor("#FFFFFF")
        halo.setAlpha(int(190 * fade))
        p.setPen(QPen(halo, 4.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(p1, p2)

        c = QColor(color)
        c.setAlpha(int(245 * fade))
        p.setPen(QPen(c, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(p1, p2)

        head = min(14.0, dist * 0.4)
        left = QPointF(p2.x() - head * math.cos(angle - 0.45), p2.y() - head * math.sin(angle - 0.45))
        right = QPointF(p2.x() - head * math.cos(angle + 0.45), p2.y() - head * math.sin(angle + 0.45))
        path = QPainterPath()
        path.moveTo(p2)
        path.lineTo(left)
        path.lineTo(right)
        path.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPath(path)

        if item.label:
            self._draw_label_tag(p, QPointF(p1.x() - 6, p1.y() - 32), item.label, color, fade)

    def _draw_label_tag(self, p: QPainter, pos: QPointF, text: str, color: QColor, fade: float) -> None:
        font = QFont("Segoe UI Variable Text")
        if not font.exactMatch():
            font = QFont("Segoe UI")
        font.setPointSizeF(9.5)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        fm = QFontMetricsF(font)
        text = text.strip()
        if len(text) > 64:
            text = text[:61] + "…"
        tw = fm.horizontalAdvance(text)
        th = fm.height()
        pad_x, pad_y = 10.0, 4.0
        w, h = tw + pad_x * 2, th + pad_y * 2
        x = max(8.0, min(self.width() - w - 8.0, pos.x()))
        y = max(8.0, min(self.height() - h - 8.0, pos.y()))
        tag = QRectF(x, y, w, h)

        # Crisp white drafting tag with dark charcoal ink (readable over any wallpaper)
        bg = QColor("#FFFFFF")
        bg.setAlpha(int(248 * fade))
        border = QColor(color)
        border.setAlpha(int(220 * fade))
        p.setPen(QPen(border, 1.25))
        p.setBrush(bg)
        p.drawRoundedRect(tag, 6.0, 6.0)

        fg = QColor("#111827")
        fg.setAlpha(int(252 * fade))
        p.setPen(fg)
        p.drawText(tag, Qt.AlignmentFlag.AlignCenter, text)
