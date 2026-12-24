"""Ultra-fast High-DPI multi-monitor capture using cached mss + OpenCV JPEG encoding."""
from __future__ import annotations

import ctypes
import io
import os
import threading
from dataclasses import dataclass

import mss
import numpy as np
from PIL import Image, ImageGrab

try:
    import cv2
except Exception:
    cv2 = None  # type: ignore[assignment]


WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011


def enable_dpi_awareness() -> None:
    """Ensure physical pixel coordinates match mss / Win32 / PyAutoGUI."""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def set_window_exclude_from_capture(hwnd: int, exclude: bool = True) -> bool:
    """Hide a top-level HWND from screen capture (Windows 10 2004+ / 11)."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        flag = WDA_EXCLUDEFROMCAPTURE if exclude else WDA_NONE
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(int(hwnd), flag))
    except Exception:
        return False


@dataclass(frozen=True)
class MonitorInfo:
    index: int
    left: int
    top: int
    width: int
    height: int
    is_primary: bool = False
    name: str = ""

    @property
    def label(self) -> str:
        if self.index == 0:
            return f"All displays ({self.width}×{self.height})"
        suffix = " • Primary" if self.is_primary else ""
        return f"Display {self.index} ({self.width}×{self.height}){suffix}"

    def norm_to_px(self, x: float, y: float) -> tuple[int, int]:
        cx = max(0.0, min(1000.0, float(x)))
        cy = max(0.0, min(1000.0, float(y)))
        px = int(round(self.left + (cx / 1000.0) * (self.width - 1)))
        py = int(round(self.top + (cy / 1000.0) * (self.height - 1)))
        return px, py

    def px_to_norm(self, px: float, py: float) -> tuple[float, float]:
        nx = ((float(px) - self.left) / max(1, self.width - 1)) * 1000.0
        ny = ((float(py) - self.top) / max(1, self.height - 1)) * 1000.0
        return max(0.0, min(1000.0, nx)), max(0.0, min(1000.0, ny))

    def norm_rect_to_px(self, x1: float, y1: float, x2: float, y2: float) -> tuple[int, int, int, int]:
        px1, py1 = self.norm_to_px(min(x1, x2), min(y1, y2))
        px2, py2 = self.norm_to_px(max(x1, x2), max(y1, y2))
        return px1, py1, max(1, px2 - px1), max(1, py2 - py1)


@dataclass
class CapturedFrame:
    jpeg_bytes: bytes
    monitor: MonitorInfo
    encoded_width: int
    encoded_height: int
    active_window: str = ""
    thumb: np.ndarray | None = None


def get_active_window_title() -> str:
    if os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _make_mss():
    return mss.MSS() if hasattr(mss, "MSS") else mss.mss()


_tls = threading.local()


def _get_thread_mss():
    sct = getattr(_tls, "sct", None)
    if sct is None:
        sct = _make_mss()
        _tls.sct = sct
    return sct


def _reset_thread_mss() -> None:
    sct = getattr(_tls, "sct", None)
    if sct is not None:
        try:
            sct.close()
        except Exception:
            pass
        _tls.sct = None


def list_monitors() -> list[MonitorInfo]:
    sct = _get_thread_mss()
    result: list[MonitorInfo] = []
    for idx, m in enumerate(sct.monitors):
        result.append(
            MonitorInfo(
                index=idx,
                left=int(m["left"]),
                top=int(m["top"]),
                width=int(m["width"]),
                height=int(m["height"]),
                is_primary=bool(m.get("is_primary", idx == 1)),
                name=str(m.get("name", "")),
            )
        )
    return result


def get_monitor(monitor_index: int = 1) -> MonitorInfo:
    monitors = list_monitors()
    for m in monitors:
        if m.index == monitor_index:
            return m
    if len(monitors) > 1:
        return monitors[1]
    return monitors[0]


def frames_similar(prev_thumb: np.ndarray | None, new_thumb: np.ndarray | None, threshold: float = 1.6) -> bool:
    """Instant mean-abs-diff check to skip unchanged static desktop frames in Live mode."""
    if prev_thumb is None or new_thumb is None or prev_thumb.shape != new_thumb.shape:
        return False
    diff = float(np.mean(np.abs(prev_thumb.astype(np.int16) - new_thumb.astype(np.int16))))
    return diff < threshold


class ScreenCapturer:
    """Thread-safe fast capturer with cached monitor info, warm mss handle & OpenCV JPEG encode."""

    def __init__(self, monitor_index: int = 1, max_width: int = 1088, quality: int = 62) -> None:
        self.monitor_index = monitor_index
        self.max_width = max(480, int(max_width))
        self.quality = max(35, min(95, int(quality)))
        self._cached_monitor: MonitorInfo | None = None

    def get_active_monitor(self, refresh: bool = False) -> MonitorInfo:
        if refresh or self._cached_monitor is None or self._cached_monitor.index != self.monitor_index:
            self._cached_monitor = get_monitor(self.monitor_index)
        return self._cached_monitor

    def capture(
        self,
        max_width: int | None = None,
        quality: int | None = None,
        with_thumb: bool = False,
    ) -> CapturedFrame:
        mon = self.get_active_monitor(refresh=False)
        target_w = max_width or self.max_width
        q = quality or self.quality
        bgr = _grab_region_bgr(mon)
        return self.encode_bgr(bgr, mon, max_width=target_w, quality=q, with_thumb=with_thumb)

    def encode_bgr(
        self,
        bgr: np.ndarray,
        mon: MonitorInfo,
        max_width: int | None = None,
        quality: int | None = None,
        with_thumb: bool = False,
    ) -> CapturedFrame:
        target_w = max_width or self.max_width
        q = quality or self.quality
        h, w = bgr.shape[:2]
        enc_w, enc_h = w, h
        thumb: np.ndarray | None = None

        if cv2 is not None:
            if w > target_w:
                scale = target_w / float(w)
                enc_w = target_w
                enc_h = max(1, int(round(h * scale)))
                bgr = cv2.resize(bgr, (enc_w, enc_h), interpolation=cv2.INTER_LINEAR)
            if with_thumb:
                small = cv2.resize(bgr, (64, 36), interpolation=cv2.INTER_AREA)
                thumb = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            ok, encoded = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(q)])
            if not ok:
                raise RuntimeError("OpenCV JPEG encode failed")
            jpeg_bytes = encoded.tobytes()
        else:
            rgb = bgr[:, :, ::-1]
            return self.encode_image(Image.fromarray(rgb), mon, max_width=target_w, quality=q, with_thumb=with_thumb)

        return CapturedFrame(
            jpeg_bytes=jpeg_bytes,
            monitor=mon,
            encoded_width=enc_w,
            encoded_height=enc_h,
            active_window=get_active_window_title(),
            thumb=thumb,
        )

    def encode_image(
        self,
        img: Image.Image,
        mon: MonitorInfo,
        max_width: int | None = None,
        quality: int | None = None,
        with_thumb: bool = False,
    ) -> CapturedFrame:
        target_w = max_width or self.max_width
        q = quality or self.quality
        if img.mode != "RGB":
            img = img.convert("RGB")
        enc_w, enc_h = img.size
        if enc_w > target_w:
            scale = target_w / float(enc_w)
            enc_w = target_w
            enc_h = max(1, int(round(img.size[1] * scale)))
            img = img.resize((enc_w, enc_h), Image.Resampling.BILINEAR)
        thumb = np.asarray(img.convert("L").resize((64, 36)), dtype=np.uint8) if with_thumb else None
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=q, optimize=False)
        return CapturedFrame(
            jpeg_bytes=buf.getvalue(),
            monitor=mon,
            encoded_width=enc_w,
            encoded_height=enc_h,
            active_window=get_active_window_title(),
            thumb=thumb,
        )


def _grab_region_bgr(mon: MonitorInfo) -> np.ndarray:
    bbox = {"left": mon.left, "top": mon.top, "width": mon.width, "height": mon.height}
    mss_err: Exception | None = None
    for attempt in range(2):
        try:
            sct = _get_thread_mss()
            shot = sct.grab(bbox)
            bgra = np.frombuffer(shot.raw, dtype=np.uint8).reshape((shot.height, shot.width, 4))
            return bgra[:, :, :3]
        except Exception as exc:
            mss_err = exc
            _reset_thread_mss()
            if attempt == 1:
                break

    try:
        img = ImageGrab.grab(
            bbox=(mon.left, mon.top, mon.left + mon.width, mon.top + mon.height),
            all_screens=(mon.index == 0),
        )
        rgb = np.asarray(img.convert("RGB"), dtype=np.uint8)
        return rgb[:, :, ::-1].copy()
    except Exception as pil_err:
        raise RuntimeError(
            f"Screen capture failed (is the desktop locked or headless?): mss={mss_err}; ImageGrab={pil_err}"
        ) from pil_err
