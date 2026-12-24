"""Safety classifier for PC actions with configurable safety levels."""
from __future__ import annotations

import re
from pathlib import Path


SAFETY_LEVELS = ("off", "destructive", "strict")

# Only genuinely dangerous / irreversible commands trigger prompts in "destructive" mode.
_DESTRUCTIVE_SHELL_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"(?:^|[;|&\n]\s*)(format|diskpart|bcdedit|sdelete)\b", re.I), "Modifies disk/boot configuration"),
    (re.compile(r"\bcipher\s+/w\b", re.I), "Wipes free disk space"),
    (re.compile(r"(?:^|[;|&\n]\s*)(shutdown|restart-computer|stop-computer|logoff)\b", re.I), "Shuts down or restarts the PC"),
    (re.compile(r"\breg\s+delete\b", re.I), "Deletes Windows registry keys"),
    (re.compile(r"\bremove-item\b.*(-recurse\b.*-force\b|-force\b.*-recurse\b)", re.I), "Recursively force-deletes files"),
    (re.compile(r"\b(rmdir|rd)\s+/s\s+/q\b|\brm\s+-[a-z]*rf\b", re.I), "Recursively force-deletes folders"),
    (re.compile(r"\b(invoke-expression|iex)\b.*(downloadstring|invoke-webrequest|iwr|irm|curl)", re.I), "Downloads and executes remote code"),
    (re.compile(r"\b(curl|irm|iwr)\b.*\|\s*(sh|bash|pwsh|powershell|iex)\b", re.I), "Pipes downloaded script to shell"),
    (re.compile(r"\b(git\s+push\b.*--force|git\s+reset\s+--hard|git\s+clean\s+-fd)", re.I), "Destructive git operation"),
    (re.compile(r"\btakeown\b|\bicacls\b.*(/reset|/grant.*everyone)", re.I), "Changes system ownership/permissions"),
    (re.compile(r"\b(stop-process|taskkill)\b.*\b(csrss|winlogon|lsass|smss|services)\b", re.I), "Stops a critical Windows process"),
]

_SENSITIVE_PATH_PARTS = (
    "\\windows\\system32",
    "\\windows\\syswow64",
    "\\program files",
    "\\.ssh\\",
    "\\.gnupg\\",
    "\\appdata\\roaming\\skyglass",
    "\\boot\\",
)


def classify_action_risk(tool_name: str, args: dict, safety_level: str = "destructive") -> tuple[bool, str]:
    """Return (requires_confirmation, human_reason) under the given safety_level."""
    level = (safety_level or "destructive").lower()
    if level == "off":
        return False, ""

    if tool_name == "run_powershell":
        cmd = str(args.get("command", "") or "").strip()
        for pattern, reason in _DESTRUCTIVE_SHELL_PATTERNS:
            if pattern.search(cmd):
                return True, f"PowerShell: {reason}"
        if level == "strict":
            return True, "Runs a PowerShell command on your PC"
        return False, ""

    if tool_name == "write_file":
        raw_path = str(args.get("path", "") or "")
        low = raw_path.replace("/", "\\").lower()
        for part in _SENSITIVE_PATH_PARTS:
            if part in low:
                return True, f"Writes to a sensitive location: {raw_path}"
        if level == "strict" and raw_path and Path(raw_path).exists():
            return True, f"Overwrites existing file: {raw_path}"
        return False, ""

    if tool_name == "hotkey":
        keys = [str(k).lower().strip() for k in (args.get("keys") or [])]
        combo = "+".join(keys)
        if combo in {"ctrl+alt+delete", "ctrl+alt+del"}:
            return True, f"System hotkey: {combo.upper()}"
        if level == "strict" and combo in {"alt+f4", "win+l"}:
            return True, f"System hotkey: {combo.upper()}"
        return False, ""

    return False, ""
