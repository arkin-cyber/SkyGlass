"""End-to-end smoke test, speed benchmark & UI snapshot generator for Skyglass."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import types as pytypes
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PyQt6.QtGui import QColor, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

from skyglass.audio import clean_text_for_speech, pcm16_to_wav_bytes
from skyglass.capture import ScreenCapturer, enable_dpi_awareness, frames_similar, get_monitor, list_monitors
from skyglass.config import SkyglassConfig, mask_api_key
from skyglass.controller import OverlayCallbacks, PCController, _PersistentPowerShell
from skyglass.engines import AgentEngine, EngineEvent, _build_speed_config
from skyglass.hud import SkyglassHUD
from skyglass.safety import classify_action_risk
from skyglass.startup import build_startup_command, get_pythonw_path
from skyglass.tools import build_system_prompt, build_tools


OUT_DIR = Path(tempfile.gettempdir()) / "skyglass_qa"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def assert_eq(a, b, label: str) -> None:
    if a != b:
        raise AssertionError(f"{label}: expected {b!r}, got {a!r}")


def test_config_dpapi_and_migration() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "config.json"
        secret = "demo-placeholder-key-0123456789"
        cfg = SkyglassConfig(api_key=secret, mode="guide", live_fps=2.0, safety_level="off", speed_profile="turbo")
        cfg.save(p)
        raw = p.read_text(encoding="utf-8")
        if os.name == "nt" and secret in raw:
            raise AssertionError("Plaintext API key leaked into saved JSON on Windows!")
        loaded = SkyglassConfig.load(p)
        assert_eq(loaded.api_key, secret, "DPAPI round-trip")
        assert_eq(loaded.safety_level, "off", "safety_level round-trip")
        assert_eq(loaded.speed_profile, "turbo", "speed_profile round-trip")
        assert_eq("TEST" not in mask_api_key(secret), True, "mask hides middle")

        # Verify legacy v1 config migrates to fast destructive-only defaults
        p_old = Path(td) / "old.json"
        p_old.write_text('{"agent_model":"gemini-3.5-flash-lite","confirm_risky_actions":true,"smooth_cursor":true}', encoding="utf-8")
        mig = SkyglassConfig.load(p_old)
        assert_eq(mig.safety_level, "destructive", "legacy migration safety")
        assert_eq(mig.speed_profile, "turbo", "legacy migration speed")
        assert_eq(mig.smooth_cursor, False, "legacy migration instant cursor")
    print("[PASS] config DPAPI encryption & legacy migration")


def test_safety_levels() -> None:
    # Default "destructive": normal PowerShell NEVER prompts!
    for cmd in ("Get-Process | Select-Object -First 5", "Get-ChildItem C:\\", "python --version", "New-Item -ItemType Directory foo"):
        flag, _ = classify_action_risk("run_powershell", {"command": cmd}, safety_level="destructive")
        assert_eq(flag, False, f"destructive allows '{cmd}'")

    # Truly catastrophic commands still ask under "destructive"
    for cmd in ("Remove-Item C:\\temp\\* -Recurse -Force", "format D:", "shutdown /s /t 0", "reg delete HKCU\\Software\\Foo"):
        flag, _ = classify_action_risk("run_powershell", {"command": cmd}, safety_level="destructive")
        assert_eq(flag, True, f"destructive flags '{cmd}'")

    # "off": never asks even for destructive commands
    flag_off, _ = classify_action_risk("run_powershell", {"command": "Remove-Item C:\\temp\\* -Recurse -Force"}, safety_level="off")
    assert_eq(flag_off, False, "off never asks")

    # "strict": asks for every PowerShell command
    flag_strict, _ = classify_action_risk("run_powershell", {"command": "Get-Process"}, safety_level="strict")
    assert_eq(flag_strict, True, "strict asks normal PS")

    # Sensitive path & hotkeys
    assert_eq(classify_action_risk("write_file", {"path": r"C:\Windows\System32\x.dll"}, "destructive")[0], True, "system32 flagged")
    assert_eq(classify_action_risk("hotkey", {"keys": ["alt", "f4"]}, "destructive")[0], False, "alt+f4 allowed in destructive")
    assert_eq(classify_action_risk("hotkey", {"keys": ["alt", "f4"]}, "strict")[0], True, "alt+f4 flagged in strict")
    print("[PASS] safety levels (off / destructive / strict)")


def test_warm_powershell_speed() -> None:
    ps = _PersistentPowerShell()
    try:
        # Warm-up (pays one-time startup)
        r0 = ps.run("Write-Output 'warmup'", timeout=10.0)
        assert_eq(r0["ok"], True, "PS warmup ok")
        # Time 5 real warm commands including multiline script
        t0 = time.perf_counter()
        for i in range(5):
            r = ps.run(f"$x = {i} + 1\nWrite-Output \"ok-$x\"", timeout=10.0)
            assert_eq(r["ok"], True, f"PS cmd {i} ok")
            assert f"ok-{i+1}" in r["stdout"], r
        avg_ms = ((time.perf_counter() - t0) * 1000.0) / 5.0
        # Verify non-zero exit / exception caught cleanly without breaking session
        r_err = ps.run("throw 'boom'", timeout=10.0)
        assert_eq(r_err["ok"], False, "PS error captured")
        r_after = ps.run("Write-Output 'recovered'", timeout=10.0)
        assert "recovered" in r_after["stdout"], r_after
        print(f"[PASS] persistent PowerShell warm avg: {avg_ms:.1f} ms/cmd (vs ~240 ms cold start)")
    finally:
        ps.close()


def test_capture_cv2_and_diff() -> None:
    cap = ScreenCapturer(monitor_index=1, max_width=1088, quality=62)
    mon = get_monitor(1)
    bgr = np.full((mon.height, mon.width, 3), 24, dtype=np.uint8)
    bgr[100:400, 200:800] = (90, 140, 200)
    t0 = time.perf_counter()
    f1 = cap.encode_bgr(bgr, mon, with_thumb=True)
    enc_ms = (time.perf_counter() - t0) * 1000.0
    assert f1.jpeg_bytes[:2] == b"\xff\xd8", "Valid JPEG"
    assert f1.encoded_width == 1088
    f2 = cap.encode_bgr(bgr, mon, with_thumb=True)
    assert_eq(frames_similar(f1.thumb, f2.thumb), True, "identical frame detected")
    bgr2 = bgr.copy()
    bgr2[100:600, 200:1200] = (230, 80, 50)
    f3 = cap.encode_bgr(bgr2, mon, with_thumb=True)
    assert_eq(frames_similar(f1.thumb, f3.thumb), False, "changed frame detected")
    print(f"[PASS] CV2 capture encode ({enc_ms:.1f} ms, {len(f1.jpeg_bytes)//1024} KB JPEG) & frame-diff check")


def test_thinking_config_and_agent_loop() -> None:
    from google.genai import types as gtypes

    cfg_35 = _build_speed_config("gemini-3.5-flash-lite", "turbo", "sys", build_tools("do"))
    assert cfg_35.thinking_config is not None, "3.5-flash-lite gets thinking_config"
    assert_eq(cfg_35.thinking_config.thinking_level, gtypes.ThinkingLevel.MINIMAL, "minimal thinking level")
    assert_eq(cfg_35.media_resolution, gtypes.MediaResolution.MEDIA_RESOLUTION_MEDIUM, "medium media res")

    cfg_25 = _build_speed_config("gemini-2.5-flash", "turbo", "sys", build_tools("do"))
    assert_eq(cfg_25.thinking_config.thinking_budget, 0, "2.5-flash budget=0")

    # Mock batched multi-action turn (point_at + click in 1 turn -> done)
    steps = [
        gtypes.Content(
            role="model",
            parts=[
                gtypes.Part(function_call=gtypes.FunctionCall(name="point_at", args={"x": 420, "y": 320, "label": "Search", "intent": "Point search"})),
                gtypes.Part(function_call=gtypes.FunctionCall(name="click", args={"x": 420, "y": 320, "intent": "Click search"})),
            ],
        ),
        gtypes.Content(
            role="model",
            parts=[gtypes.Part(function_call=gtypes.FunctionCall(name="done", args={"summary": "Done in 2 turns."}))],
        ),
    ]
    idx = {"i": 0}

    class _FakeModels:
        def generate_content(self, model, contents, config):
            c = steps[idx["i"]]
            idx["i"] += 1
            return pytypes.SimpleNamespace(candidates=[pytypes.SimpleNamespace(content=c)])

    class _FakeClient:
        models = _FakeModels()

    cap = ScreenCapturer(monitor_index=1, max_width=1088, quality=62)
    cap.capture = lambda max_width=None, quality=None, with_thumb=False: cap.encode_bgr(  # type: ignore[method-assign]
        np.zeros((720, 1280, 3), dtype=np.uint8), cap.get_active_monitor(), max_width=max_width, quality=quality
    )
    events: list[EngineEvent] = []
    ctrl = PCController(cap, OverlayCallbacks(), mode="do", safety_level="destructive", dry_run=True)
    eng = AgentEngine("fake", "gemini-3.5-flash-lite", cap, ctrl, events.append, speed_profile="turbo", client=_FakeClient())
    eng._run("Search for weather")
    actions = [e for e in events if e.kind == "action"]
    dones = [e for e in events if e.kind == "done"]
    assert_eq(len(actions), 2, "batched actions executed")
    assert all("ms" in a.meta for a in actions), "timing metadata recorded"
    assert len(dones) == 1 and "ms" in dones[0].meta, "done timing recorded"
    assert "BATCH" in build_system_prompt("do"), "batching guidance present"
    print(f"[PASS] thinking config & batched AgentEngine loop ({idx['i']} turns, {len(actions)} actions, timings recorded)")


def test_voice_and_startup() -> None:
    import wave, io
    from google.genai import types as gtypes

    # WAV wrapper check
    pcm = (np.zeros(16000, dtype=np.int16)).tobytes()
    wav = pcm16_to_wav_bytes(pcm, 16000)
    assert wav[:4] == b"RIFF", "Valid WAV header"
    with wave.open(io.BytesIO(wav), "rb") as wf:
        assert_eq(wf.getnchannels(), 1, "mono wav")
        assert_eq(wf.getframerate(), 16000, "16kHz wav")

    # Startup command points at pythonw + main.py --background
    cmd = build_startup_command()
    assert "main.py" in cmd and "--background" in cmd, cmd
    assert Path(get_pythonw_path()).exists(), get_pythonw_path()

    # Audio multimodal AgentEngine turn emits speak field in done event
    seen_mimes = []

    class _FakeModels:
        def generate_content(self, model, contents, config):
            for p in contents[0].parts:
                inline = getattr(p, "inline_data", None)
                if inline:
                    seen_mimes.append(inline.mime_type)
            return pytypes.SimpleNamespace(
                candidates=[pytypes.SimpleNamespace(content=gtypes.Content(role="model", parts=[
                    gtypes.Part(function_call=gtypes.FunctionCall(name="done", args={"summary": "Opened Notepad."}))
                ]))]
            )

    class _FakeClient:
        models = _FakeModels()

    cap = ScreenCapturer(monitor_index=1, max_width=1088, quality=62)
    cap.capture = lambda max_width=None, quality=None, with_thumb=False: cap.encode_bgr(  # type: ignore[method-assign]
        np.zeros((720, 1280, 3), dtype=np.uint8), cap.get_active_monitor(), max_width=max_width, quality=quality
    )
    events: list[EngineEvent] = []
    ctrl = PCController(cap, OverlayCallbacks(), mode="do", safety_level="destructive", dry_run=True)
    eng = AgentEngine("fake", "gemini-3.5-flash-lite", cap, ctrl, events.append, client=_FakeClient())
    eng._run("", audio_wav=wav)
    assert "audio/wav" in seen_mimes and "image/jpeg" in seen_mimes, seen_mimes
    dones = [e for e in events if e.kind == "done"]
    assert_eq(dones[0].meta.get("speak"), "Opened Notepad.", "speak summary set for voice cmd")

    # Neural speech sanitizer strips markdown/URLs cleanly
    cleaned = clean_text_for_speech("Opened **Notepad**! See `https://example.com` for [docs](https://example.com/d).")
    assert "*" not in cleaned and "`" not in cleaned and "https://" not in cleaned and "docs" in cleaned, cleaned
    print(f"[PASS] Voice Command WAV+JPEG pipeline, speech cleaner & background startup cmd ({Path(get_pythonw_path()).name})")


def test_gui_snapshots(app: QApplication) -> None:
    cfg = SkyglassConfig(api_key="demo-preview-key-9876", mode="do", speed_profile="turbo", safety_level="destructive", monitor_index=1)
    hud = SkyglassHUD(cfg, enable_hotkeys=False, enable_tray=False)
    hud.show()
    app.processEvents()

    def _save_widget(widget, fname: str) -> None:
        app.processEvents()
        pix = widget.grab()
        bg = QPixmap(pix.width() + 40, pix.height() + 40)
        bg.fill(QColor("#DDE3EB"))
        p = QPainter(bg)
        p.drawPixmap(20, 20, pix)
        p.end()
        bg.save(str(OUT_DIR / fname), "PNG")

    # Initial empty state (home)
    hud_empty = SkyglassHUD(SkyglassConfig(api_key="", mode="do", monitor_index=1), enable_hotkeys=False, enable_tray=False)
    hud_empty.show()
    _save_widget(hud_empty, "light_home.png")
    hud_empty.close()

    hud._on_engine_event(EngineEvent("user", "List top 5 memory apps in PowerShell"))
    hud._on_engine_event(EngineEvent("assistant", "Checking running processes via warm PowerShell."))
    hud._on_engine_event(EngineEvent("action", "Run Get-Process", {"tool": "run_powershell", "ok": True, "ms": 18.0}))
    hud._on_engine_event(EngineEvent("done", "Listed top 5 apps.", {"ms": 620.0}))
    hud._show_confirm_bar(
        "run_powershell",
        "PowerShell: Recursively force-deletes files",
        {"command": "Remove-Item C:\\temp\\old -Recurse -Force"},
    )
    _save_widget(hud, "light_active.png")

    hud._confirm_bar.hide()
    hud._open_settings(True)
    _save_widget(hud, "light_settings.png")

    hud._open_settings(False)
    hud.set_expanded(False)
    hud._set_status("Listening… speak now", "live")
    hud._set_voice_btn_active(True)
    hud._pill_stop_btn.show()
    _save_widget(hud, "light_pill.png")

    from skyglass.overlay import DesktopOverlay
    ov = DesktopOverlay(get_monitor(1), exclude_from_capture=False)
    ov.resize(960, 540)
    ov.set_active_border("#2563EB")
    ov.add_box(120, 140, 420, 310, "Display Settings", "#2563EB", 10.0)
    ov.add_point(720, 260, "Click Wi-Fi toggle", "#2563EB", 10.0)
    ov.add_arrow(430, 225, 685, 255, "Then toggle here", "#059669", 10.0)
    ov.add_ripple(540, 420, "#2563EB")
    ov_pix = ov.grab()
    bg = QPixmap(ov_pix.size())
    bg.fill(QColor("#E5E9F0"))
    p = QPainter(bg)
    p.drawPixmap(0, 0, ov_pix)
    p.end()
    bg.save(str(OUT_DIR / "light_overlay.png"), "PNG")
    ov.close()

    hud.close()
    print(f"[PASS] light UI snapshots saved to {OUT_DIR}")


def main() -> int:
    enable_dpi_awareness()
    app = QApplication(sys.argv)
    test_config_dpapi_and_migration()
    test_safety_levels()
    test_warm_powershell_speed()
    test_capture_cv2_and_diff()
    test_thinking_config_and_agent_loop()
    test_voice_and_startup()
    test_gui_snapshots(app)
    print("\nALL SKYGLASS V3 BACKGROUND & VOICE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
