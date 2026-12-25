"""Fast cached Windows app indexer (Start Menu .lnk, Desktop, App Paths, LocalAppData, PATH)."""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path


_SKIP_WORDS = ("uninstall", "readme", "release notes", "help", "documentation", "manual", "website", "changelog", "license")
_GENERIC_QUERY_WORDS = {"the", "this", "that", "it", "app", "file", "folder", "page", "tab", "window", "menu", "link", "here"}

_LOCK = threading.Lock()
_CACHE: list[tuple[str, str, str]] = []  # (normalized_name, display_name, target_path)
_EXACT: dict[str, tuple[str, str]] = {}
_BUILT_AT = 0.0
_TTL_SECONDS = 300.0


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _is_skipped(name: str) -> bool:
    low = name.lower()
    return any(w in low for w in _SKIP_WORDS)


def _scan_shortcuts(root: Path, seen: dict[str, tuple[str, str]]) -> None:
    if not root.exists():
        return
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    name = entry.name
                    if entry.is_dir(follow_symlinks=False):
                        # Skip hidden/system/prestage folders
                        if not name.startswith("."):
                            stack.append(Path(entry.path))
                        continue
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in {".lnk", ".appref-ms"}:
                        continue
                    stem = os.path.splitext(name)[0].strip()
                    if not stem or _is_skipped(stem):
                        continue
                    key = _norm(stem)
                    if key and key not in seen:
                        seen[key] = (stem, entry.path)
        except OSError:
            continue


def _scan_app_paths(seen: dict[str, tuple[str, str]]) -> None:
    if os.name != "nt":
        return
    try:
        import winreg
    except Exception:
        return
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths") as base:
                idx = 0
                while True:
                    try:
                        sub = winreg.EnumKey(base, idx)
                        idx += 1
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(base, sub) as sk:
                            val, _ = winreg.QueryValueEx(sk, None)
                    except OSError:
                        continue
                    path = str(val or "").strip().strip('"')
                    if not path or not os.path.exists(path):
                        continue
                    stem = os.path.splitext(sub)[0].strip()
                    key = _norm(stem)
                    if key and key not in seen:
                        seen[key] = (stem, path)
        except OSError:
            continue


def _scan_local_programs(seen: dict[str, tuple[str, str]]) -> None:
    """Shallow 1-level scan of %LOCALAPPDATA%\\Programs for desktop .exe binaries."""
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs"
    if not base.exists():
        return
    try:
        with os.scandir(base) as it:
            for d in it:
                if not d.is_dir(follow_symlinks=False) or d.name.startswith("."):
                    continue
                try:
                    with os.scandir(d.path) as sub:
                        for f in sub:
                            if not f.is_file(follow_symlinks=False):
                                continue
                            if os.path.splitext(f.name)[1].lower() != ".exe":
                                continue
                            stem = os.path.splitext(f.name)[0].strip()
                            if not stem or _is_skipped(stem):
                                continue
                            key = _norm(stem)
                            if key and key not in seen:
                                seen[key] = (stem, f.path)
                except OSError:
                    continue
    except OSError:
        return


def _ensure_index(force: bool = False) -> tuple[dict[str, tuple[str, str]], list[tuple[str, str, str]]]:
    global _CACHE, _EXACT, _BUILT_AT
    now = time.monotonic()
    with _LOCK:
        if not force and _CACHE and (now - _BUILT_AT) < _TTL_SECONDS:
            return _EXACT, _CACHE

    seen: dict[str, tuple[str, str]] = {}
    if os.name == "nt":
        _scan_shortcuts(Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs", seen)
        _scan_shortcuts(Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs", seen)
        _scan_shortcuts(Path.home() / "Desktop", seen)
        _scan_app_paths(seen)
        _scan_local_programs(seen)

    items = [(k, v[0], v[1]) for k, v in seen.items()]
    with _LOCK:
        _EXACT = seen
        _CACHE = items
        _BUILT_AT = time.monotonic()
        return _EXACT, _CACHE


def warm_app_index() -> None:
    """Populate the app index in a background daemon thread at startup."""
    threading.Thread(target=lambda: _ensure_index(force=False), daemon=True).start()


def resolve_app(query: str, *, allow_fuzzy: bool = True) -> tuple[str, str] | None:
    """Resolve an app name like 'opencode' -> ('OpenCode', '...\\OpenCode.lnk')."""
    raw = (query or "").strip()
    if not raw or len(raw) > 48:
        return None
    words = raw.lower().split()
    if not words or any(w in _GENERIC_QUERY_WORDS for w in words):
        return None
    qkey = _norm(raw)
    if len(qkey) < 2:
        return None

    exact, items = _ensure_index()

    # 1. Exact normalized match against Start Menu / Desktop / App Paths / LocalPrograms
    if qkey in exact:
        return exact[qkey]

    # 2. Direct executable on PATH
    found_path = shutil.which(raw)
    if found_path:
        return (raw, found_path)

    if not allow_fuzzy or len(qkey) < 4:
        return None

    # 3. Prefix match (prefer shortest display name, e.g. 'blender' -> 'Blender 4.2')
    prefix_hits = [(len(disp), disp, path) for k, disp, path in items if k.startswith(qkey)]
    if prefix_hits:
        prefix_hits.sort()
        _, disp, path = prefix_hits[0]
        return (disp, path)

    # 4. Contained match (only when query is clearly specific)
    if len(qkey) >= 5:
        sub_hits = [(len(disp), disp, path) for k, disp, path in items if qkey in k]
        if sub_hits:
            sub_hits.sort()
            _, disp, path = sub_hits[0]
            return (disp, path)

    return None


def index_size() -> int:
    _, items = _ensure_index()
    return len(items)
