"""Deterministic ~5-20 ms local fast-path for single unambiguous desktop commands."""
from __future__ import annotations

import re

from skyglass.app_index import resolve_app

# If a command looks compound or requires seeing/understanding the screen, skip fast-path immediately.
_COMPLEX_RE = re.compile(
    r"(\band\b|\bthen\b|,|;|\?|\btype\b|\bwrite\b|\bdraw\b|\bsearch\b|\bfind\b|\bcheck\b|\bshow\b|\bexplain\b|\bread\b|\bclick\b|\bscroll\b|\bpoint\b|\bhighlight\b|\bwhat\b|\bwhy\b|\bhow\b)",
    re.I,
)

_SITE_URLS = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "reddit": "https://www.reddit.com",
    "chatgpt": "https://chatgpt.com",
    "whatsapp": "https://web.whatsapp.com",
    "netflix": "https://www.netflix.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
}

_KNOWN_APPS = {
    "chrome", "google chrome", "edge", "microsoft edge", "firefox",
    "notepad", "calculator", "calc", "explorer", "file explorer", "files",
    "terminal", "windows terminal", "powershell", "cmd", "command prompt",
    "paint", "mspaint", "settings", "windows settings", "task manager",
    "vscode", "vs code", "code", "word", "excel", "powerpoint",
    "spotify", "discord",
}

_CLOSE_PROC = {
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "firefox": "firefox",
    "notepad": "notepad",
    "paint": "mspaint",
    "calculator": "CalculatorApp",
    "calc": "CalculatorApp",
    "word": "WINWORD",
    "excel": "EXCEL",
    "powerpoint": "POWERPNT",
    "spotify": "Spotify",
    "discord": "Discord",
    "vscode": "Code",
    "vs code": "Code",
    "control panel": "control",
}

_EXACT_HOTKEYS: dict[str, tuple[list[str], str]] = {
    "minimize all": (["win", "d"], "Show desktop"),
    "show desktop": (["win", "d"], "Show desktop"),
    "switch window": (["alt", "tab"], "Switch window"),
    "alt tab": (["alt", "tab"], "Switch window"),
    "new tab": (["ctrl", "t"], "Open new tab"),
    "close tab": (["ctrl", "w"], "Close tab"),
    "take screenshot": (["win", "shift", "s"], "Open snip tool"),
    "screenshot": (["win", "shift", "s"], "Open snip tool"),
    "copy": (["ctrl", "c"], "Copy"),
    "paste": (["ctrl", "v"], "Paste"),
    "undo": (["ctrl", "z"], "Undo"),
    "redo": (["ctrl", "y"], "Redo"),
    "save": (["ctrl", "s"], "Save"),
    "refresh": (["f5"], "Refresh"),
    "play": (["playpause"], "Play / Pause"),
    "pause": (["playpause"], "Play / Pause"),
    "play pause": (["playpause"], "Play / Pause"),
    "mute": (["volumemute"], "Toggle mute"),
    "unmute": (["volumemute"], "Toggle mute"),
    "volume up": (["volumeup"], "Volume up"),
    "volume down": (["volumedown"], "Volume down"),
    "next track": (["nexttrack"], "Next track"),
    "previous track": (["prevtrack"], "Previous track"),
}


def match_fast_action(prompt: str) -> tuple[str, dict, str, str] | None:
    """Return (tool_name, args, action_label, done_summary) or None to use Gemini."""
    raw = (prompt or "").strip()
    if not raw or len(raw) > 56:
        return None
    low = re.sub(r"[.!]+$", "", raw.lower()).strip()
    low = re.sub(r"^(please|hey|skyglass|can you|could you)\s+", "", low).strip()

    # Exact single hotkeys / media keys take priority (zero regex needed)
    if low in _EXACT_HOTKEYS:
        keys, label = _EXACT_HOTKEYS[low]
        if len(keys) == 1:
            return ("press_key", {"key": keys[0]}, label, f"{label}.")
        return ("hotkey", {"keys": keys}, label, f"{label}.")

    if _COMPLEX_RE.search(low):
        return None

    # Open URL / known site / known app / ANY installed Windows app (Start Menu, Desktop, App Paths, PATH)
    m_open = re.match(r"^(?:open|launch|start)\s+(.+)$", low)
    if m_open:
        target = m_open.group(1).strip()
        if target.startswith(("http://", "https://")):
            return ("open_app", {"target": target}, f"Open {target}", f"Opened {target}.")
        if target in _SITE_URLS:
            return ("open_app", {"target": _SITE_URLS[target]}, f"Open {target.title()}", f"Opened {target.title()}.")
        if target in _KNOWN_APPS:
            return ("open_app", {"target": target}, f"Open {target.title()}", f"Opened {target.title()}.")
        # Ignore vague phrases ("open my file", "open the menu") — resolve real installed apps only
        if len(target.split()) <= 3:
            found = resolve_app(target, allow_fuzzy=True)
            if found is not None:
                disp, path = found
                return ("open_app", {"target": path}, f"Open {disp}", f"Opened {disp}.")
        return None

    # Graceful close (CloseMainWindow — never force-kills unsaved docs)
    m_close = re.match(r"^close\s+(.+)$", low)
    if m_close:
        app = m_close.group(1).strip()
        proc = _CLOSE_PROC.get(app)
        if proc:
            if proc == "control":
                cmd = "Get-Process | Where-Object { $_.MainWindowTitle -match 'Control Panel' } | ForEach-Object { $_.CloseMainWindow() | Out-Null }"
            else:
                cmd = f"Get-Process -Name '{proc}' -ErrorAction SilentlyContinue | ForEach-Object {{ $_.CloseMainWindow() | Out-Null }}"
            return ("run_powershell", {"command": cmd}, f"Close {app.title()}", f"Sent close to {app.title()}.")

    return None
