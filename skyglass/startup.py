"""Windows background startup, shortcut & single-instance helpers for Skyglass."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
MAIN_SCRIPT = ROOT_DIR / "main.py"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_REG_NAME = "Skyglass"


def get_pythonw_path() -> str:
    exe = Path(sys.executable)
    pw = exe.with_name("pythonw.exe")
    return str(pw if pw.exists() else exe)


def build_startup_command() -> str:
    return f'"{get_pythonw_path()}" "{MAIN_SCRIPT}" --background'


def is_startup_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_REG_NAME)
            return bool(val and "main.py" in str(val))
    except Exception:
        return False


def set_startup_enabled(enabled: bool) -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Auto-start is Windows-only."
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_REG_NAME, 0, winreg.REG_SZ, build_startup_command())
                return True, "Skyglass will start silently in the tray with Windows."
            try:
                winreg.DeleteValue(key, RUN_REG_NAME)
            except FileNotFoundError:
                pass
            return True, "Removed Skyglass from Windows startup."
    except Exception as exc:
        return False, f"Could not update startup setting: {exc}"


def create_desktop_shortcut() -> tuple[bool, str]:
    if os.name != "nt":
        return False, "Shortcuts are Windows-only."
    try:
        import win32com.client  # type: ignore[import-untyped]
        desktop = Path(os.path.join(os.path.expanduser("~"), "Desktop"))
        lnk_path = desktop / "Skyglass.lnk"
        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut = shell.CreateShortCut(str(lnk_path))
        shortcut.Targetpath = get_pythonw_path()
        shortcut.Arguments = f'"{MAIN_SCRIPT}"'
        shortcut.WorkingDirectory = str(ROOT_DIR)
        shortcut.Description = "Skyglass — Gemini AI PC Companion"
        shortcut.save()
        return True, f"Shortcut created on Desktop ({lnk_path.name})."
    except Exception as exc:
        return False, f"Shortcut creation failed: {exc}"
