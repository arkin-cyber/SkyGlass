"""Fast PC control executor with warm persistent PowerShell, safety levels, and physical override."""
from __future__ import annotations

import base64
import math
import os
import queue
import subprocess
import threading
import time
import uuid
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import pyautogui
import pyperclip

from skyglass.app_index import resolve_app
from skyglass.capture import ScreenCapturer, get_active_window_title
from skyglass.safety import classify_action_risk

try:
    import win32con
    import win32gui
except Exception:
    win32con = None  # type: ignore[assignment]
    win32gui = None  # type: ignore[assignment]

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.0  # zero artificial pause between actions for raw speed


ANNOTATION_TOOLS = {"highlight_region", "point_at", "draw_arrow", "clear_annotations"}
READ_ONLY_TOOLS = {"list_windows", "read_clipboard", "read_file", "ask_user", "done"} | ANNOTATION_TOOLS
GUIDE_TOOLS = READ_ONLY_TOOLS
DO_EXTRA_TOOLS = {
    "click",
    "double_click",
    "right_click",
    "move_mouse",
    "drag",
    "scroll",
    "type_text",
    "press_key",
    "hotkey",
    "open_app",
    "focus_window",
    "write_clipboard",
    "write_file",
    "run_powershell",
    "wait",
}

_APP_ALIASES = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "firefox": "firefox",
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "files": "explorer.exe",
    "terminal": "wt.exe",
    "windows terminal": "wt.exe",
    "powershell": "powershell.exe",
    "cmd": "cmd.exe",
    "command prompt": "cmd.exe",
    "paint": "mspaint.exe",
    "settings": "ms-settings:",
    "windows settings": "ms-settings:",
    "task manager": "taskmgr.exe",
    "vscode": "code",
    "vs code": "code",
    "code": "code",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "spotify": "spotify:",
    "discord": "discord:",
}


class _PersistentPowerShell:
    """Warm hidden PowerShell session (~10-20 ms/cmd instead of ~240 ms cold start)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._reader: threading.Thread | None = None

    def _start(self) -> None:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self._lines = queue.Queue()
        self._proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NoLogo", "-ExecutionPolicy", "Bypass", "-Command", "-"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        proc = self._proc
        q = self._lines

        def _read_stdout() -> None:
            try:
                assert proc.stdout is not None
                for line in proc.stdout:
                    q.put(line)
            finally:
                q.put(None)

        self._reader = threading.Thread(target=_read_stdout, daemon=True)
        self._reader.start()
        assert self._proc.stdin is not None
        self._proc.stdin.write("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; $ProgressPreference='SilentlyContinue'\n")
        self._proc.stdin.flush()

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass

    def run(self, command: str, timeout: float = 20.0, stop_event: threading.Event | None = None) -> dict[str, Any]:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._start()
            # Drain any leftover output
            while not self._lines.empty():
                try:
                    self._lines.get_nowait()
                except queue.Empty:
                    break

            token = f"__SG_END_{uuid.uuid4().hex}__"
            b64 = base64.b64encode(command.encode("utf-8")).decode("ascii")
            wrapper = (
                f"$__sg_ok=0; try {{ $__sg_s=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}')); "
                f"Invoke-Expression $__sg_s; if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {{ $__sg_ok=$LASTEXITCODE }} "
                f"}} catch {{ Write-Output ('ERROR: ' + $_.Exception.Message); $__sg_ok=1 }}; "
                f"Write-Output ('{token}:' + $__sg_ok)\n"
            )
            try:
                assert self._proc is not None and self._proc.stdin is not None
                self._proc.stdin.write(wrapper)
                self._proc.stdin.flush()
            except Exception:
                self.close()
                return self._cold_fallback(command, timeout)

            out: list[str] = []
            deadline = time.monotonic() + timeout
            while True:
                if stop_event is not None and stop_event.is_set():
                    self.close()
                    return {"ok": False, "error": "Stopped by user"}
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.close()
                    return {"ok": False, "error": f"PowerShell command timed out after {int(timeout)}s"}
                try:
                    line = self._lines.get(timeout=min(0.15, remaining))
                except queue.Empty:
                    continue
                if line is None:
                    self.close()
                    return {"ok": False, "error": "PowerShell session ended unexpectedly", "stdout": "".join(out)[-4000:]}
                if token in line:
                    tail = line.split(f"{token}:", 1)[-1].strip()
                    try:
                        code = int(tail)
                    except ValueError:
                        code = 0
                    text = "".join(out)[-4000:]
                    return {"ok": code == 0, "exit_code": code, "stdout": text, "stderr": ""}
                out.append(line)

    @staticmethod
    def _cold_fallback(command: str, timeout: float) -> dict[str, Any]:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NoLogo", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            creationflags=creationflags,
        )
        return {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "stdout": (proc.stdout or "")[-4000:],
            "stderr": (proc.stderr or "")[-2000:],
        }


@dataclass
class OverlayCallbacks:
    show_box: Callable[[float, float, float, float, str, str, float], None] | None = None
    show_point: Callable[[float, float, str, str, float], None] | None = None
    show_arrow: Callable[[float, float, float, float, str, str, float], None] | None = None
    show_ripple: Callable[[float, float, str], None] | None = None
    clear_annotations: Callable[[], None] | None = None


class PCController:
    """Executes structured tool calls from Gemini on Windows with raw speed and configurable safety."""

    def __init__(
        self,
        capturer: ScreenCapturer,
        overlay: OverlayCallbacks | None = None,
        confirm_callback: Callable[[str, str, dict[str, Any]], bool] | None = None,
        on_override: Callable[[str], None] | None = None,
        *,
        mode: str = "do",
        safety_level: str = "destructive",
        mouse_override_enabled: bool = False,
        mouse_override_distance_px: int = 220,
        smooth_cursor: bool = False,
        show_click_ripples: bool = True,
        dry_run: bool = False,
    ) -> None:
        self.capturer = capturer
        self.overlay = overlay or OverlayCallbacks()
        self.confirm_callback = confirm_callback
        self.on_override = on_override
        self.mode = mode
        self.safety_level = safety_level
        self.mouse_override_enabled = mouse_override_enabled
        self.mouse_override_distance_px = mouse_override_distance_px
        self.smooth_cursor = smooth_cursor
        self.show_click_ripples = show_click_ripples
        self.dry_run = dry_run

        self._stop_event = threading.Event()
        self._last_agent_pos: tuple[int, int] | None = None
        self._override_triggered = False
        self._ps = _PersistentPowerShell()

    def close(self) -> None:
        self._ps.close()

    def warm_shell(self) -> None:
        """Optionally spin up the warm PowerShell pipe in the background."""
        if not self.dry_run:
            threading.Thread(target=lambda: self._ps.run("''", timeout=5.0), daemon=True).start()

    def reset_run(self) -> None:
        self._stop_event.clear()
        self._override_triggered = False
        self._last_agent_pos = None

    def request_stop(self) -> None:
        self._stop_event.set()

    @property
    def stopped(self) -> bool:
        return self._stop_event.is_set()

    def _check_physical_override(self) -> str | None:
        if self.dry_run or not self.mouse_override_enabled or self._last_agent_pos is None:
            return None
        try:
            cx, cy = pyautogui.position()
        except Exception:
            return None
        lx, ly = self._last_agent_pos
        dist = math.hypot(cx - lx, cy - ly)
        if dist >= self.mouse_override_distance_px:
            self._override_triggered = True
            self._stop_event.set()
            msg = f"Paused: you moved the mouse ({int(dist)} px override)"
            if self.on_override:
                self.on_override(msg)
            return msg
        return None

    def _record_agent_pos(self) -> None:
        try:
            pos = pyautogui.position()
            self._last_agent_pos = (int(pos.x), int(pos.y))
        except Exception:
            pass

    def _move_to_norm(self, x: float, y: float) -> tuple[int, int]:
        mon = self.capturer.get_active_monitor()
        px, py = mon.norm_to_px(x, y)
        if not self.dry_run:
            dur = 0.08 if self.smooth_cursor else 0.0
            pyautogui.moveTo(px, py, duration=dur)
            self._record_agent_pos()
        return px, py

    def execute(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        args = dict(args or {})

        if self._stop_event.is_set():
            return {"ok": False, "error": "Stopped by user"}

        if name in DO_EXTRA_TOOLS:
            override_msg = self._check_physical_override()
            if override_msg:
                return {"ok": False, "error": override_msg}

        if self.mode == "ask" and name not in {"list_windows", "read_clipboard", "read_file", "ask_user", "done"}:
            return {
                "ok": False,
                "error": f"Tool '{name}' is blocked in Ask mode. Answer the user without controlling the PC.",
            }
        if self.mode == "guide" and name in DO_EXTRA_TOOLS:
            return {
                "ok": False,
                "error": f"Tool '{name}' is blocked in Guide mode. Use point_at/highlight_region/draw_arrow to show the user instead.",
            }

        # Configurable safety gate (defaults to "destructive": normal PowerShell never prompts!)
        if self.safety_level != "off" and not self.dry_run:
            needs_confirm, reason = classify_action_risk(name, args, safety_level=self.safety_level)
            if needs_confirm:
                if self.confirm_callback is None:
                    return {"ok": False, "error": f"Blocked risky action ({reason}): no confirmation handler"}
                approved = self.confirm_callback(name, reason, args)
                if not approved or self._stop_event.is_set():
                    return {"ok": False, "error": f"User denied action: {reason}"}

        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {"ok": False, "error": f"Unknown tool: {name}"}

        try:
            result = handler(args)
            if self._stop_event.is_set() and name not in {"done", "ask_user"}:
                return {"ok": False, "error": "Stopped by user"}
            return result
        except pyautogui.FailSafeException:
            self._stop_event.set()
            msg = "Emergency failsafe triggered (mouse moved to screen corner)"
            if self.on_override:
                self.on_override(msg)
            return {"ok": False, "error": msg}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    # --- Mouse tools ---

    def _tool_click(self, args: dict[str, Any]) -> dict[str, Any]:
        x, y = float(args["x"]), float(args["y"])
        btn = str(args.get("button", "left")).lower()
        if btn not in {"left", "right", "middle"}:
            btn = "left"
        if self.show_click_ripples and self.overlay.show_ripple:
            self.overlay.show_ripple(x, y, "#2563EB" if btn == "left" else "#B45309")
        px, py = self._move_to_norm(x, y)
        if not self.dry_run:
            pyautogui.click(px, py, button=btn)
            self._record_agent_pos()
        return {"ok": True, "action": "click", "button": btn, "px": px, "py": py, "active_window": get_active_window_title()}

    def _tool_double_click(self, args: dict[str, Any]) -> dict[str, Any]:
        x, y = float(args["x"]), float(args["y"])
        if self.show_click_ripples and self.overlay.show_ripple:
            self.overlay.show_ripple(x, y, "#059669")
        px, py = self._move_to_norm(x, y)
        if not self.dry_run:
            pyautogui.doubleClick(px, py)
            self._record_agent_pos()
        return {"ok": True, "action": "double_click", "px": px, "py": py, "active_window": get_active_window_title()}

    def _tool_right_click(self, args: dict[str, Any]) -> dict[str, Any]:
        args = dict(args)
        args["button"] = "right"
        return self._tool_click(args)

    def _tool_move_mouse(self, args: dict[str, Any]) -> dict[str, Any]:
        x, y = float(args["x"]), float(args["y"])
        px, py = self._move_to_norm(x, y)
        return {"ok": True, "action": "move_mouse", "px": px, "py": py}

    def _tool_drag(self, args: dict[str, Any]) -> dict[str, Any]:
        sx, sy = float(args["start_x"]), float(args["start_y"])
        ex, ey = float(args["end_x"]), float(args["end_y"])
        mon = self.capturer.get_active_monitor()
        px1, py1 = mon.norm_to_px(sx, sy)
        px2, py2 = mon.norm_to_px(ex, ey)
        if self.show_click_ripples and self.overlay.show_arrow:
            self.overlay.show_arrow(sx, sy, ex, ey, "", "#2563EB", 0.8)
        if not self.dry_run:
            pyautogui.moveTo(px1, py1, duration=0.0)
            pyautogui.dragTo(px2, py2, duration=0.14, button="left")
            self._record_agent_pos()
        return {"ok": True, "action": "drag", "from": [px1, py1], "to": [px2, py2]}

    def _tool_scroll(self, args: dict[str, Any]) -> dict[str, Any]:
        amount = int(args.get("amount", -5))
        if "x" in args and "y" in args:
            self._move_to_norm(float(args["x"]), float(args["y"]))
        if not self.dry_run:
            pyautogui.scroll(amount * 120)
            self._record_agent_pos()
        return {"ok": True, "action": "scroll", "amount": amount}

    # --- Keyboard tools ---

    def _tool_type_text(self, args: dict[str, Any]) -> dict[str, Any]:
        text = str(args.get("text", ""))
        press_enter = bool(args.get("press_enter", False))
        if not self.dry_run:
            # Instant clipboard paste for anything non-tiny, multiline, or Unicode
            if any(ord(ch) > 127 for ch in text) or "\n" in text or len(text) > 12:
                prev = ""
                try:
                    prev = pyperclip.paste()
                except Exception:
                    pass
                pyperclip.copy(text)
                time.sleep(0.015)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.025)
                if prev:
                    try:
                        pyperclip.copy(prev)
                    except Exception:
                        pass
            else:
                pyautogui.write(text, interval=0.0)
            if press_enter:
                pyautogui.press("enter")
        return {"ok": True, "action": "type_text", "length": len(text), "press_enter": press_enter}

    def _tool_press_key(self, args: dict[str, Any]) -> dict[str, Any]:
        key = str(args.get("key", "")).lower().strip()
        if not key:
            return {"ok": False, "error": "Missing key name"}
        key = _normalize_key(key)
        if not self.dry_run:
            pyautogui.press(key)
        return {"ok": True, "action": "press_key", "key": key}

    def _tool_hotkey(self, args: dict[str, Any]) -> dict[str, Any]:
        keys = [_normalize_key(str(k).lower().strip()) for k in (args.get("keys") or []) if str(k).strip()]
        if not keys:
            return {"ok": False, "error": "Missing keys list"}
        if not self.dry_run:
            pyautogui.hotkey(*keys)
        return {"ok": True, "action": "hotkey", "keys": keys}

    # --- App, window, clipboard, shell & file tools ---

    def _tool_open_app(self, args: dict[str, Any]) -> dict[str, Any]:
        target = str(args.get("target", "")).strip()
        if not target:
            return {"ok": False, "error": "Missing target app or URL"}
        if target.startswith(("http://", "https://")):
            if not self.dry_run:
                webbrowser.open(target)
            return {"ok": True, "opened": target}

        # Direct existing file/shortcut path or known alias first, then cached Start Menu/App Paths index
        mapped = _APP_ALIASES.get(target.lower(), target)
        if not os.path.exists(mapped) and not mapped.endswith(":"):
            resolved = resolve_app(target, allow_fuzzy=True)
            if resolved is not None:
                mapped = resolved[1]

        if not self.dry_run:
            if mapped.endswith(":"):
                os.startfile(mapped)
            else:
                try:
                    os.startfile(mapped)
                except OSError:
                    subprocess.Popen(mapped, shell=True)
            time.sleep(0.10)
        return {"ok": True, "opened": mapped, "active_window": get_active_window_title()}

    def _tool_list_windows(self, args: dict[str, Any]) -> dict[str, Any]:
        windows: list[dict[str, Any]] = []
        if win32gui is not None:
            def _enum(hwnd: int, _extra: Any) -> None:
                if win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd).strip()
                    if title:
                        windows.append({"hwnd": int(hwnd), "title": title})
            win32gui.EnumWindows(_enum, None)
        return {"ok": True, "active_window": get_active_window_title(), "windows": windows[:40]}

    def _tool_focus_window(self, args: dict[str, Any]) -> dict[str, Any]:
        query = str(args.get("title_contains", "")).strip().lower()
        if not query:
            return {"ok": False, "error": "Missing title_contains"}
        if win32gui is None:
            return {"ok": False, "error": "pywin32 not available"}
        match: tuple[int, str] | None = None

        def _enum(hwnd: int, _extra: Any) -> None:
            nonlocal match
            if match is None and win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd).strip()
                if title and query in title.lower():
                    match = (int(hwnd), title)

        win32gui.EnumWindows(_enum, None)
        if match is None:
            return {"ok": False, "error": f"No visible window matching '{query}'"}
        hwnd, title = match
        if not self.dry_run:
            try:
                if win32con and win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pyautogui.press("alt")
                win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.08)
        return {"ok": True, "focused": title}

    def _tool_read_clipboard(self, args: dict[str, Any]) -> dict[str, Any]:
        text = pyperclip.paste()
        if len(text) > 4000:
            text = text[:4000] + "\n…[truncated]"
        return {"ok": True, "text": text}

    def _tool_write_clipboard(self, args: dict[str, Any]) -> dict[str, Any]:
        text = str(args.get("text", ""))
        if not self.dry_run:
            pyperclip.copy(text)
        return {"ok": True, "length": len(text)}

    def _tool_read_file(self, args: dict[str, Any]) -> dict[str, Any]:
        raw = str(args.get("path", "")).strip()
        if not raw:
            return {"ok": False, "error": "Missing path"}
        p = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not p.exists():
            return {"ok": False, "error": f"File not found: {p}"}
        if p.is_dir():
            entries = sorted(x.name + ("/" if x.is_dir() else "") for x in list(p.iterdir())[:100])
            return {"ok": True, "type": "directory", "path": str(p), "entries": entries}
        text = p.read_text(encoding="utf-8", errors="replace")
        if len(text) > 8000:
            text = text[:8000] + "\n…[truncated]"
        return {"ok": True, "type": "file", "path": str(p), "content": text}

    def _tool_write_file(self, args: dict[str, Any]) -> dict[str, Any]:
        raw = str(args.get("path", "")).strip()
        content = str(args.get("content", ""))
        if not raw:
            return {"ok": False, "error": "Missing path"}
        p = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not self.dry_run:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        return {"ok": True, "path": str(p), "bytes": len(content.encode("utf-8"))}

    def _tool_run_powershell(self, args: dict[str, Any]) -> dict[str, Any]:
        command = str(args.get("command", "")).strip()
        timeout = max(2, min(60, int(args.get("timeout", 20))))
        if not command:
            return {"ok": False, "error": "Missing command"}
        if self.dry_run:
            return {"ok": True, "dry_run": True, "command": command}
        return self._ps.run(command, timeout=float(timeout), stop_event=self._stop_event)

    def _tool_wait(self, args: dict[str, Any]) -> dict[str, Any]:
        secs = max(0.05, min(8.0, float(args.get("seconds", 0.4))))
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if self._stop_event.is_set():
                return {"ok": False, "error": "Stopped by user"}
            time.sleep(0.04)
        return {"ok": True, "waited": secs}

    # --- Annotation / Skydive guidance tools ---

    def _tool_highlight_region(self, args: dict[str, Any]) -> dict[str, Any]:
        x1, y1 = float(args["x1"]), float(args["y1"])
        x2, y2 = float(args["x2"]), float(args["y2"])
        label = str(args.get("label", ""))
        color = str(args.get("color", "#2563EB"))
        duration = max(2.0, min(20.0, float(args.get("duration", 8.0))))
        if self.overlay.show_box:
            self.overlay.show_box(x1, y1, x2, y2, label, color, duration)
        return {"ok": True, "action": "highlight_region", "label": label}

    def _tool_point_at(self, args: dict[str, Any]) -> dict[str, Any]:
        x, y = float(args["x"]), float(args["y"])
        label = str(args.get("label", ""))
        color = str(args.get("color", "#2563EB"))
        duration = max(2.0, min(20.0, float(args.get("duration", 8.0))))
        if self.overlay.show_point:
            self.overlay.show_point(x, y, label, color, duration)
        return {"ok": True, "action": "point_at", "label": label}

    def _tool_draw_arrow(self, args: dict[str, Any]) -> dict[str, Any]:
        x1, y1 = float(args["from_x"]), float(args["from_y"])
        x2, y2 = float(args["to_x"]), float(args["to_y"])
        label = str(args.get("label", ""))
        color = str(args.get("color", "#059669"))
        duration = max(2.0, min(20.0, float(args.get("duration", 8.0))))
        if self.overlay.show_arrow:
            self.overlay.show_arrow(x1, y1, x2, y2, label, color, duration)
        return {"ok": True, "action": "draw_arrow", "label": label}

    def _tool_clear_annotations(self, args: dict[str, Any]) -> dict[str, Any]:
        if self.overlay.clear_annotations:
            self.overlay.clear_annotations()
        return {"ok": True, "action": "clear_annotations"}

    # --- Loop control tools ---

    def _tool_ask_user(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "question": str(args.get("question", ""))}

    def _tool_done(self, args: dict[str, Any]) -> dict[str, Any]:
        return {"ok": True, "summary": str(args.get("summary", "Done."))}


def _normalize_key(key: str) -> str:
    aliases = {
        "return": "enter",
        "control": "ctrl",
        "control_l": "ctrl",
        "control_r": "ctrl",
        "windows": "win",
        "super": "win",
        "meta": "win",
        "command": "win",
        "escape": "esc",
        "arrowup": "up",
        "arrowdown": "down",
        "arrowleft": "left",
        "arrowright": "right",
        "page_up": "pageup",
        "page_down": "pagedown",
        "bksp": "backspace",
        "del": "delete",
        "spacebar": "space",
    }
    return aliases.get(key, key)
