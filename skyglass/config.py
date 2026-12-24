"""Skyglass configuration & Windows DPAPI-protected API key storage."""
from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


APP_NAME = "Skyglass"
APP_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / APP_NAME
CONFIG_PATH = APP_DIR / "config.json"


# --- Windows DPAPI helpers for encrypting the API key at rest ---

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_protect(secret: str) -> str | None:
    if os.name != "nt" or not secret:
        return None
    try:
        raw = secret.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DATA_BLOB(len(raw), buf)
        blob_out = _DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in), "SkyglassAPIKey", None, None, None, 0, ctypes.byref(blob_out)
        )
        if not ok:
            return None
        try:
            encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
            return base64.b64encode(encrypted).decode("ascii")
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def _dpapi_unprotect(encoded: str) -> str | None:
    if os.name != "nt" or not encoded:
        return None
    try:
        raw = base64.b64decode(encoded.encode("ascii"))
        buf = ctypes.create_string_buffer(raw, len(raw))
        blob_in = _DATA_BLOB(len(raw), buf)
        blob_out = _DATA_BLOB()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        )
        if not ok:
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8")
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return None


def mask_api_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return "•" * len(key)
    return f"{key[:4]}••••{key[-4:]}"


VOICES = ["Puck", "Charon", "Kore", "Fenrir", "Aoede"]
NATURAL_VOICES: list[tuple[str, str]] = [
    ("Aria (US · Natural)", "en-US-AriaNeural"),
    ("Ava (US · Warm)", "en-US-AvaMultilingualNeural"),
    ("Andrew (US · Calm Male)", "en-US-AndrewMultilingualNeural"),
    ("Brian (US · Clear Male)", "en-US-BrianMultilingualNeural"),
    ("Emma (US · Bright)", "en-US-EmmaMultilingualNeural"),
    ("Guy (US · Classic Male)", "en-US-GuyNeural"),
    ("Hollie (UK · Natural)", "en-GB-HollieNeural"),
    ("Oliver (UK · Male)", "en-GB-OliverNeural"),
    ("Neerja (IN · Natural)", "en-IN-NeerjaNeural"),
    ("Prabhat (IN · Male)", "en-IN-PrabhatNeural"),
]
DEFAULT_TTS_VOICE = "en-US-AriaNeural"
MODES = ["do", "guide", "ask"]
SPEED_PROFILES = ["turbo", "balanced", "deep"]
SAFETY_LEVELS = ["off", "destructive", "strict"]

DEFAULT_AGENT_MODEL = "gemini-2.5-flash"
DEFAULT_LIVE_MODEL = "gemini-live-1"


def profile_capture_params(profile: str) -> tuple[int, int, int]:
    """Return (agent_frame_width, live_frame_width, jpeg_quality) for the chosen speed profile."""
    if profile == "deep":
        return (1600, 1280, 80)
    if profile == "balanced":
        return (1280, 1152, 70)
    return (1088, 1024, 62)  # turbo: ultra-fast upload + crisp UI legibility


@dataclass
class SkyglassConfig:
    api_key: str = ""
    agent_model: str = DEFAULT_AGENT_MODEL
    live_model: str = DEFAULT_LIVE_MODEL
    voice: str = "Puck"
    mode: str = "do"  # "do" | "guide" | "ask"
    speed_profile: str = "turbo"  # "turbo" | "balanced" | "deep"
    safety_level: str = "destructive"  # "off" | "destructive" | "strict"
    monitor_index: int = 1  # 1-based mss monitor index (0 = all)
    live_fps: float = 1.5
    max_frame_width: int = 1024
    agent_frame_width: int = 1088
    jpeg_quality: int = 62
    max_agent_steps: int = 25
    mouse_override_enabled: bool = False  # opt-in so slight mouse movement never cancels runs
    mouse_override_distance_px: int = 220
    always_on_top: bool = True
    exclude_from_capture: bool = True
    smooth_cursor: bool = False  # instant cursor snap by default for raw speed
    show_click_ripples: bool = True
    mouse_override_opt_in: bool = False
    start_in_background: bool = False
    speak_replies: bool = True  # read back concise reply using natural neural voice
    tts_voice: str = DEFAULT_TTS_VOICE
    tts_rate: str = "+8%"
    custom_instructions: str = ""
    discovered_agent_models: list[str] = field(default_factory=list)
    discovered_live_models: list[str] = field(default_factory=list)

    def effective_api_key(self) -> str:
        """Environment variable takes precedence if set, else saved key."""
        return (
            os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
            or self.api_key
            or ""
        ).strip()

    def api_key_source(self) -> str:
        if os.environ.get("GEMINI_API_KEY"):
            return "env"
        if os.environ.get("GOOGLE_API_KEY"):
            return "env"
        if self.api_key:
            return "encrypted" if os.name == "nt" else "saved"
        return "not set"

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = asdict(self)
        raw_key = data.pop("api_key", "")
        if raw_key:
            encrypted = _dpapi_protect(raw_key)
            if encrypted:
                data["api_key_dpapi"] = encrypted
                data["api_key_plain"] = ""
            else:
                data["api_key_dpapi"] = ""
                data["api_key_plain"] = raw_key
        else:
            data["api_key_dpapi"] = ""
            data["api_key_plain"] = ""
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "SkyglassConfig":
        if not path.exists():
            return cls()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return cls()
        api_key = ""
        if data.get("api_key_dpapi"):
            api_key = _dpapi_unprotect(data["api_key_dpapi"]) or ""
        elif data.get("api_key_plain"):
            api_key = str(data["api_key_plain"])
        elif data.get("api_key"):
            api_key = str(data["api_key"])

        valid_fields = {f for f in cls.__dataclass_fields__.keys() if f != "api_key"}
        kwargs = {k: v for k, v in data.items() if k in valid_fields}
        kwargs["api_key"] = api_key

        # Migrate older configs cleanly to faster defaults without nagging on harmless PowerShell
        if "safety_level" not in data:
            kwargs["safety_level"] = "destructive"
        if "speed_profile" not in data:
            kwargs["speed_profile"] = "turbo"
            kwargs["smooth_cursor"] = False
            aw, lw, q = profile_capture_params("turbo")
            kwargs["agent_frame_width"] = aw
            kwargs["max_frame_width"] = lw
            kwargs["jpeg_quality"] = q
        if "mouse_override_opt_in" not in data and data.get("mouse_override_distance_px", 90) == 90:
            kwargs["mouse_override_enabled"] = False
            kwargs["mouse_override_distance_px"] = 220

        cfg = cls(**kwargs)
        if cfg.mode not in MODES:
            cfg.mode = "do"
        if cfg.voice not in VOICES:
            cfg.voice = "Puck"
        if cfg.speed_profile not in SPEED_PROFILES:
            cfg.speed_profile = "turbo"
        if cfg.safety_level not in SAFETY_LEVELS:
            cfg.safety_level = "destructive"
        cfg.live_fps = max(0.3, min(4.0, float(cfg.live_fps)))
        cfg.max_agent_steps = max(3, min(60, int(cfg.max_agent_steps)))
        cfg.jpeg_quality = max(40, min(95, int(cfg.jpeg_quality)))
        cfg.mouse_override_distance_px = max(35, min(400, int(cfg.mouse_override_distance_px)))
        return cfg
