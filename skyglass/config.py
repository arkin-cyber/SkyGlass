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
SPEED_PROFILES = ["lightning", "turbo", "balanced", "deep"]
SAFETY_LEVELS = ["off", "destructive", "strict"]

DEFAULT_AGENT_MODEL = "gemini-2.5-flash"
DEFAULT_LIVE_MODEL = "gemini-live-1"

PROVIDERS: dict[str, dict[str, Any]] = {
    "gemini": {
        "label": "Google Gemini",
        "short": "Gemini",
        "default_base_url": "",
        "default_model": "gemini-2.5-flash",
        "needs_key": True,
        "show_base_url": False,
        "supports_live": True,
        "supports_stt": True,
        "key_placeholder": "Paste AIza… key from Google AI Studio",
        "env_vars": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "capability_note": "All features: Vision, streaming tools, Quick Voice (Speak), and Live Voice.",
    },
    "openai": {
        "label": "OpenAI",
        "short": "OpenAI",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "needs_key": True,
        "show_base_url": False,
        "supports_live": False,
        "supports_stt": True,
        "key_placeholder": "Paste sk-… key from platform.openai.com",
        "env_vars": ("OPENAI_API_KEY",),
        "capability_note": "Vision, streaming tools, Quick Voice (Whisper). Live Voice requires a Gemini key.",
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "short": "Claude",
        "default_base_url": "https://api.anthropic.com/v1",
        "default_model": "claude-sonnet-4-20250514",
        "needs_key": True,
        "show_base_url": False,
        "supports_live": False,
        "supports_stt": False,
        "key_placeholder": "Paste sk-ant-… key from console.anthropic.com",
        "env_vars": ("ANTHROPIC_API_KEY",),
        "capability_note": "Vision & streaming tools. No native STT/Live endpoint (save a Gemini key for Live).",
    },
    "openrouter": {
        "label": "OpenRouter",
        "short": "OpenRouter",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "openai/gpt-4o-mini",
        "needs_key": True,
        "show_base_url": True,
        "supports_live": False,
        "supports_stt": False,
        "key_placeholder": "Paste sk-or-… key from openrouter.ai",
        "env_vars": ("OPENROUTER_API_KEY",),
        "capability_note": "Vision & streaming tools across 100+ models. No native STT/Live endpoint.",
    },
    "groq": {
        "label": "Groq",
        "short": "Groq",
        "default_base_url": "https://api.groq.com/openai/v1",
        "default_model": "meta-llama/llama-4-scout-17b-16e-instruct",
        "needs_key": True,
        "show_base_url": True,
        "supports_live": False,
        "supports_stt": True,
        "key_placeholder": "Paste gsk_… key from console.groq.com",
        "env_vars": ("GROQ_API_KEY",),
        "capability_note": "Fast vision, streaming tools, Quick Voice (Whisper Turbo). Live requires Gemini key.",
    },
    "ollama": {
        "label": "Ollama (Local)",
        "short": "Ollama",
        "default_base_url": "http://localhost:11434/v1",
        "default_model": "qwen2.5vl",
        "needs_key": False,
        "show_base_url": True,
        "supports_live": False,
        "supports_stt": False,
        "key_placeholder": "Not required for local Ollama (optional)",
        "env_vars": (),
        "capability_note": "Local & private, no API key needed. Use a vision+tools model (e.g. qwen2.5vl, llama3.2-vision).",
    },
    "custom": {
        "label": "Custom (OpenAI-compatible)",
        "short": "Custom",
        "default_base_url": "http://localhost:1234/v1",
        "default_model": "",
        "needs_key": False,
        "show_base_url": True,
        "supports_live": False,
        "supports_stt": False,
        "key_placeholder": "Optional API key (leave blank for LM Studio / local)",
        "env_vars": (),
        "capability_note": "Any OpenAI-compatible server (LM Studio, vLLM, Together, etc.). Vision + tools required.",
    },
}

PROVIDER_IDS = list(PROVIDERS.keys())


def profile_capture_params(profile: str) -> tuple[int, int, int]:
    """Return (agent_frame_width, live_frame_width, jpeg_quality) for the chosen speed profile."""
    if profile == "deep":
        return (1600, 1280, 80)
    if profile == "balanced":
        return (1280, 1152, 70)
    if profile == "turbo":
        return (1088, 1024, 62)
    return (896, 896, 54)  # lightning: Skydive-speed upload + low visual prefill tokens


@dataclass
class SkyglassConfig:
    provider: str = "gemini"
    api_key: str = ""
    agent_model: str = DEFAULT_AGENT_MODEL
    live_model: str = DEFAULT_LIVE_MODEL
    provider_api_keys: dict[str, str] = field(default_factory=dict)
    provider_models: dict[str, str] = field(default_factory=dict)
    provider_base_urls: dict[str, str] = field(default_factory=dict)
    provider_discovered_models: dict[str, list[str]] = field(default_factory=dict)
    voice: str = "Puck"
    mode: str = "do"  # "do" | "guide" | "ask"
    speed_profile: str = "lightning"  # "lightning" | "turbo" | "balanced" | "deep"
    safety_level: str = "destructive"  # "off" | "destructive" | "strict"
    monitor_index: int = 1  # 1-based mss monitor index (0 = all)
    live_fps: float = 1.5
    max_frame_width: int = 896
    agent_frame_width: int = 896
    jpeg_quality: int = 54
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

    def _sync_legacy_gemini_fields(self) -> None:
        if self.api_key and not self.provider_api_keys.get("gemini"):
            self.provider_api_keys["gemini"] = self.api_key
        elif "gemini" in self.provider_api_keys:
            self.api_key = self.provider_api_keys["gemini"]

        if self.agent_model and not self.provider_models.get("gemini"):
            self.provider_models["gemini"] = self.agent_model
        elif self.provider_models.get("gemini"):
            self.agent_model = self.provider_models["gemini"]

        if self.discovered_agent_models and not self.provider_discovered_models.get("gemini"):
            self.provider_discovered_models["gemini"] = list(self.discovered_agent_models)
        elif self.provider_discovered_models.get("gemini"):
            self.discovered_agent_models = list(self.provider_discovered_models["gemini"])

    def set_provider_key(self, provider: str, key: str) -> None:
        pid = provider if provider in PROVIDERS else "gemini"
        clean = (key or "").strip()
        if clean:
            self.provider_api_keys[pid] = clean
        else:
            self.provider_api_keys.pop(pid, None)
        if pid == "gemini":
            self.api_key = clean

    def set_provider_model(self, provider: str, model: str) -> None:
        pid = provider if provider in PROVIDERS else "gemini"
        clean = (model or "").strip()
        if clean:
            self.provider_models[pid] = clean
        elif pid in self.provider_models:
            self.provider_models.pop(pid, None)
        if pid == "gemini" and clean:
            self.agent_model = clean

    def set_provider_discovered_models(self, provider: str, models: list[str]) -> None:
        pid = provider if provider in PROVIDERS else "gemini"
        clean_list = list(dict.fromkeys(m for m in models if m))
        self.provider_discovered_models[pid] = clean_list
        if pid == "gemini":
            self.discovered_agent_models = list(clean_list)

    def effective_api_key(self, provider: str | None = None) -> str:
        """Environment variable takes precedence if set, else saved key for that provider."""
        pid = (provider or self.provider or "gemini")
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        for env_name in meta.get("env_vars", ()):
            val = os.environ.get(env_name, "").strip()
            if val:
                return val
        if pid == "gemini":
            return (self.provider_api_keys.get("gemini") or self.api_key or "").strip()
        return (self.provider_api_keys.get(pid) or "").strip()

    def saved_api_key(self, provider: str | None = None) -> str:
        pid = (provider or self.provider or "gemini")
        if pid == "gemini":
            return (self.provider_api_keys.get("gemini") or self.api_key or "").strip()
        return (self.provider_api_keys.get(pid) or "").strip()

    def api_key_source(self, provider: str | None = None) -> str:
        pid = (provider or self.provider or "gemini")
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        for env_name in meta.get("env_vars", ()):
            if os.environ.get(env_name, "").strip():
                return "env"
        if self.saved_api_key(pid):
            return "encrypted" if os.name == "nt" else "saved"
        return "local" if not meta.get("needs_key", True) else "not set"

    def effective_base_url(self, provider: str | None = None) -> str:
        pid = (provider or self.provider or "gemini")
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        custom = (self.provider_base_urls.get(pid) or "").strip()
        return (custom or str(meta.get("default_base_url", ""))).rstrip("/")

    def effective_agent_model(self, provider: str | None = None) -> str:
        pid = (provider or self.provider or "gemini")
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        chosen = (self.provider_models.get(pid) or "").strip()
        if chosen:
            return chosen
        if pid == "gemini" and self.agent_model:
            return self.agent_model
        return str(meta.get("default_model", ""))

    def is_provider_ready(self, provider: str | None = None) -> bool:
        pid = (provider or self.provider or "gemini")
        meta = PROVIDERS.get(pid, PROVIDERS["gemini"])
        if meta.get("needs_key", True):
            return bool(self.effective_api_key(pid))
        return bool(self.effective_base_url(pid))

    def save(self, path: Path = CONFIG_PATH) -> None:
        self._sync_legacy_gemini_fields()
        path.parent.mkdir(parents=True, exist_ok=True)
        data: dict[str, Any] = asdict(self)
        raw_key = data.pop("api_key", "")
        raw_provider_keys: dict[str, str] = dict(data.pop("provider_api_keys", {}) or {})
        if raw_key and not raw_provider_keys.get("gemini"):
            raw_provider_keys["gemini"] = raw_key

        gem_key = raw_provider_keys.get("gemini", "")
        if gem_key:
            encrypted = _dpapi_protect(gem_key)
            if encrypted:
                data["api_key_dpapi"] = encrypted
                data["api_key_plain"] = ""
            else:
                data["api_key_dpapi"] = ""
                data["api_key_plain"] = gem_key
        else:
            data["api_key_dpapi"] = ""
            data["api_key_plain"] = ""

        keys_dpapi: dict[str, str] = {}
        keys_plain: dict[str, str] = {}
        for pid, secret in raw_provider_keys.items():
            clean = (secret or "").strip()
            if not clean:
                continue
            enc = _dpapi_protect(clean)
            if enc:
                keys_dpapi[pid] = enc
            else:
                keys_plain[pid] = clean
        data["provider_api_keys_dpapi"] = keys_dpapi
        data["provider_api_keys_plain"] = keys_plain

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

        provider_api_keys: dict[str, str] = {}
        for pid, enc in (data.get("provider_api_keys_dpapi") or {}).items():
            if isinstance(enc, str) and enc:
                dec = _dpapi_unprotect(enc)
                if dec:
                    provider_api_keys[str(pid)] = dec
        for pid, plain in (data.get("provider_api_keys_plain") or {}).items():
            if isinstance(plain, str) and plain and str(pid) not in provider_api_keys:
                provider_api_keys[str(pid)] = plain
        if api_key and "gemini" not in provider_api_keys:
            provider_api_keys["gemini"] = api_key
        elif "gemini" in provider_api_keys and not api_key:
            api_key = provider_api_keys["gemini"]

        valid_fields = {
            f for f in cls.__dataclass_fields__.keys()
            if f not in ("api_key", "provider_api_keys")
        }
        kwargs = {k: v for k, v in data.items() if k in valid_fields}
        kwargs["api_key"] = api_key
        kwargs["provider_api_keys"] = provider_api_keys

        # Normalize nested dict types safely
        for dict_field in ("provider_models", "provider_base_urls"):
            raw_d = kwargs.get(dict_field)
            kwargs[dict_field] = {str(k): str(v) for k, v in raw_d.items()} if isinstance(raw_d, dict) else {}
        raw_disc = kwargs.get("provider_discovered_models")
        if isinstance(raw_disc, dict):
            kwargs["provider_discovered_models"] = {
                str(k): [str(x) for x in v] for k, v in raw_disc.items() if isinstance(v, list)
            }
        else:
            kwargs["provider_discovered_models"] = {}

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
        cfg._sync_legacy_gemini_fields()
        if cfg.provider not in PROVIDERS:
            cfg.provider = "gemini"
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
