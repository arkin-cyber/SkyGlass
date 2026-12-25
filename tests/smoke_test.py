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
from skyglass.providers import AnthropicEngine, OpenAICompatEngine, discover_provider_models
from skyglass.safety import classify_action_risk
from skyglass.startup import build_startup_command, get_pythonw_path
from skyglass.tools import build_anthropic_tools, build_openai_tools, build_system_prompt, build_tools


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


def test_multi_provider_config_and_schemas() -> None:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "mp_config.json"
        cfg = SkyglassConfig(provider="openai", mode="do")
        cfg.set_provider_key("gemini", "demo-gem-key-111111")
        cfg.set_provider_key("openai", "demo-oai-key-222222")
        cfg.set_provider_key("anthropic", "demo-ant-key-333333")
        cfg.provider_base_urls["custom"] = "http://localhost:1234/v1/"
        cfg.set_provider_model("openai", "gpt-4o-mini")
        cfg.save(p)

        raw = p.read_text(encoding="utf-8")
        if os.name == "nt":
            for sec in ("demo-gem-key-111111", "demo-oai-key-222222", "demo-ant-key-333333"):
                if sec in raw:
                    raise AssertionError(f"Plaintext provider key leaked into JSON: {sec}")

        loaded = SkyglassConfig.load(p)
        assert_eq(loaded.provider, "openai", "provider round-trip")
        assert_eq(loaded.saved_api_key("gemini"), "demo-gem-key-111111", "gemini key round-trip")
        assert_eq(loaded.saved_api_key("openai"), "demo-oai-key-222222", "openai key round-trip")
        assert_eq(loaded.saved_api_key("anthropic"), "demo-ant-key-333333", "anthropic key round-trip")
        assert_eq(loaded.effective_base_url("custom"), "http://localhost:1234/v1", "custom base url trimmed")
        assert_eq(loaded.is_provider_ready("ollama"), True, "ollama ready without key")
        assert_eq(loaded.is_provider_ready("openai"), True, "openai ready with key")
        assert_eq(loaded.is_provider_ready("groq"), False, "groq not ready without key")

    # Legacy Gemini-only JSON migrates into provider_api_keys["gemini"]
    with tempfile.TemporaryDirectory() as td:
        p_leg = Path(td) / "legacy.json"
        p_leg.write_text('{"api_key_plain":"demo-legacy-gem-key","agent_model":"gemini-3.5-flash-lite"}', encoding="utf-8")
        mig = SkyglassConfig.load(p_leg)
        assert_eq(mig.provider, "gemini", "legacy defaults to gemini")
        assert_eq(mig.saved_api_key("gemini"), "demo-legacy-gem-key", "legacy key migrated")
        assert_eq(mig.effective_agent_model("gemini"), "gemini-3.5-flash-lite", "legacy model migrated")

    # Tool schemas across all modes
    for mode, expected_count in (("do", 24), ("guide", 9), ("ask", 5)):
        oa = build_openai_tools(mode)
        an = build_anthropic_tools(mode)
        assert_eq(len(oa), expected_count, f"openai {mode} tool count")
        assert_eq(len(an), expected_count, f"anthropic {mode} tool count")
        assert all(t["type"] == "function" and t["function"]["parameters"]["type"] == "object" for t in oa), mode
        assert all(t["input_schema"]["type"] == "object" for t in an), mode
        if mode == "do":
            hk_oa = next(t for t in oa if t["function"]["name"] == "hotkey")
            assert_eq(hk_oa["function"]["parameters"]["properties"]["keys"]["type"], "array", "hotkey keys array")
            assert_eq(hk_oa["function"]["parameters"]["properties"]["keys"]["items"]["type"], "string", "hotkey items string")
    print("[PASS] multi-provider DPAPI config, legacy migration & OpenAI/Anthropic tool schemas")


def test_http_streaming_providers() -> None:
    import json
    import httpx

    cap = ScreenCapturer(monitor_index=1, max_width=896, quality=54)
    cap.capture = lambda max_width=None, quality=None, with_thumb=False: cap.encode_bgr(  # type: ignore[method-assign]
        np.zeros((720, 1280, 3), dtype=np.uint8), cap.get_active_monitor(), max_width=max_width, quality=quality
    )

    # 1) Model discovery mocks (OpenAI-compat & Anthropic)
    def _disc_handler(req: httpx.Request) -> httpx.Response:
        if "anthropic.com" in str(req.url):
            assert req.headers.get("x-api-key") == "ant-demo"
            assert req.headers.get("anthropic-version") == "2023-06-01"
            return httpx.Response(200, json={"data": [{"id": "claude-3-5-haiku-latest"}, {"id": "claude-sonnet-4-20250514"}]})
        if "localhost:11434" in str(req.url):
            assert "authorization" not in {k.lower() for k in req.headers.keys()}, "ollama sends no auth header"
            return httpx.Response(200, json={"data": [{"id": "llama3"}, {"id": "qwen2.5vl:7b"}]})
        return httpx.Response(200, json={"data": [{"id": "whisper-1"}, {"id": "gpt-4o"}, {"id": "gpt-4o-mini"}]})

    with httpx.Client(transport=httpx.MockTransport(_disc_handler)) as hc:
        ok_oa, _, oa_models, _ = discover_provider_models("openai", "oai-demo", http_client=hc)
        assert_eq(ok_oa, True, "openai discover ok")
        assert_eq(oa_models, ["gpt-4o-mini", "gpt-4o"], "whisper skipped & gpt-4o-mini ranked first")

        ok_an, _, an_models, _ = discover_provider_models("anthropic", "ant-demo", http_client=hc)
        assert_eq(ok_an, True, "anthropic discover ok")
        assert_eq(an_models[0], "claude-sonnet-4-20250514", "sonnet ranked first")

        ok_ol, _, ol_models, _ = discover_provider_models("ollama", "", http_client=hc)
        assert_eq(ok_ol, True, "ollama key-less discover ok")
        assert_eq(ol_models[0], "qwen2.5vl:7b", "vision ollama model ranked first")

    # 2) OpenAI-compatible SSE chunked tool_calls + image trimming + Whisper voice command
    oa_calls = {"n": 0, "saw_tool_role": False, "saw_whisper": False}

    def _oa_handler(req: httpx.Request) -> httpx.Response:
        if str(req.url).endswith("/audio/transcriptions"):
            oa_calls["saw_whisper"] = True
            return httpx.Response(200, json={"text": "Search the top bar"})
        body = json.loads(req.content.decode("utf-8"))
        oa_calls["n"] += 1
        if oa_calls["n"] == 1:
            sse = "\n".join([
                'data: {"choices":[{"delta":{"content":"Looking..."}}]}',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","function":{"name":"point_","arguments":"{\\"x\\":500,"}}]}}]}',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"name":"at","arguments":"\\"y\\":300,\\"label\\":\\"Search\\"}"}}]}}]}',
                'data: {"choices":[{"delta":{"tool_calls":[{"index":1,"id":"call_2","function":{"name":"click","arguments":"{\\"x\\":500,\\"y\\":300}"}}]}}]}',
                'data: [DONE]',
            ]) + "\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))
        roles = [m["role"] for m in body["messages"]]
        oa_calls["saw_tool_role"] = "tool" in roles
        img_count = sum(
            1
            for m in body["messages"]
            if isinstance(m.get("content"), list)
            for p in m["content"]
            if isinstance(p, dict) and p.get("type") == "image_url"
        )
        assert_eq(img_count, 1, "lightning keeps only 1 image in OpenAI history")
        sse2 = 'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_3","function":{"name":"done","arguments":"{\\"summary\\":\\"Clicked Search.\\"}"}}]}}]}\ndata: [DONE]\n'
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse2.encode("utf-8"))

    pcm = np.zeros(8000, dtype=np.int16).tobytes()
    wav = pcm16_to_wav_bytes(pcm, 16000)
    with httpx.Client(transport=httpx.MockTransport(_oa_handler)) as hc:
        events: list[EngineEvent] = []
        ctrl = PCController(cap, OverlayCallbacks(), mode="do", safety_level="destructive", dry_run=True)
        eng = OpenAICompatEngine(
            "openai", "oai-demo", "gpt-4o-mini", "https://api.openai.com/v1",
            cap, ctrl, events.append, speed_profile="lightning", http_client=hc,
        )
        eng._run("", audio_wav=wav)
        assert_eq(oa_calls["saw_whisper"], True, "whisper called for OpenAI voice")
        assert_eq(oa_calls["saw_tool_role"], True, "tool role message sent")
        assert_eq(len([e for e in events if e.kind == "action"]), 2, "chunked SSE tool_calls executed")
        dones = [e for e in events if e.kind == "done"]
        assert_eq(dones[0].meta.get("speak"), "Clicked Search.", "voice speak summary preserved")

    # 3) Anthropic SSE tool_use + input_json_delta + honest audio error
    an_calls = {"n": 0, "saw_tool_result": False}

    def _an_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        an_calls["n"] += 1
        if an_calls["n"] == 1:
            sse = "\n".join([
                'data: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}',
                'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Checking."}}',
                'data: {"type":"content_block_stop","index":0}',
                'data: {"type":"content_block_start","index":1,"content_block":{"type":"tool_use","id":"toolu_1","name":"point_at"}}',
                'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"{\\"x\\":200,"}}',
                'data: {"type":"content_block_delta","index":1,"delta":{"type":"input_json_delta","partial_json":"\\"y\\":400,\\"label\\":\\"Menu\\"}"}}',
                'data: {"type":"content_block_stop","index":1}',
            ]) + "\n"
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode("utf-8"))
        last_user = body["messages"][-1]["content"]
        an_calls["saw_tool_result"] = any(isinstance(b, dict) and b.get("type") == "tool_result" for b in last_user)
        img_count = sum(
            1
            for m in body["messages"]
            if isinstance(m.get("content"), list)
            for b in m["content"]
            if isinstance(b, dict) and b.get("type") == "image"
        )
        assert_eq(img_count, 1, "lightning keeps only 1 image in Anthropic history")
        sse2 = "\n".join([
            'data: {"type":"content_block_start","index":0,"content_block":{"type":"tool_use","id":"toolu_2","name":"done"}}',
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":"{\\"summary\\":\\"Pointed at Menu.\\"}"}}',
            'data: {"type":"content_block_stop","index":0}',
        ]) + "\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse2.encode("utf-8"))

    with httpx.Client(transport=httpx.MockTransport(_an_handler)) as hc:
        events_an: list[EngineEvent] = []
        ctrl = PCController(cap, OverlayCallbacks(), mode="do", safety_level="destructive", dry_run=True)
        eng_an = AnthropicEngine(
            "anthropic", "ant-demo", "claude-sonnet-4-20250514", "https://api.anthropic.com/v1",
            cap, ctrl, events_an.append, speed_profile="lightning", http_client=hc,
        )
        eng_an._run("Point to menu")
        assert_eq(an_calls["saw_tool_result"], True, "anthropic tool_result sent")
        assert_eq(len([e for e in events_an if e.kind == "action"]), 1, "anthropic tool_use executed")
        assert_eq([e for e in events_an if e.kind == "done"][0].text, "Pointed at Menu.", "anthropic done")

        # Voice command on Anthropic gives honest clear error
        events_err: list[EngineEvent] = []
        eng_an2 = AnthropicEngine(
            "anthropic", "ant-demo", "claude-sonnet-4-20250514", "https://api.anthropic.com/v1",
            cap, ctrl, events_err.append, http_client=hc,
        )
        eng_an2._run("", audio_wav=wav)
        errs = [e for e in events_err if e.kind == "error"]
        assert len(errs) == 1 and "speech-to-text" in errs[0].text.lower(), errs

    # 4) Fast-path works on non-Gemini engines too
    events_fp: list[EngineEvent] = []
    ctrl = PCController(cap, OverlayCallbacks(), mode="do", safety_level="destructive", dry_run=True)
    eng_fp = OpenAICompatEngine("ollama", "", "qwen2.5vl", "http://localhost:11434/v1", cap, ctrl, events_fp.append)
    eng_fp._run("show desktop")
    assert any(e.meta.get("fastpath") for e in events_fp), "fastpath runs on OpenAICompatEngine"

    print("[PASS] HTTP SSE streaming (OpenAI-compat, Whisper STT, Ollama key-less, Anthropic tool_use, discovery & fast-path)")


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

    # Also verify Ollama (local) settings view & OpenAI home badge
    p_idx = hud._provider_combo.findData("ollama")
    hud._provider_combo.setCurrentIndex(p_idx)
    app.processEvents()
    _save_widget(hud, "light_settings_ollama.png")

    hud_oai_cfg = SkyglassConfig(provider="openai", mode="do", speed_profile="lightning", monitor_index=1)
    hud_oai_cfg.set_provider_key("openai", "demo-oai-preview-key-9876")
    hud2 = SkyglassHUD(hud_oai_cfg, enable_hotkeys=False, enable_tray=False)
    hud2.show()
    _save_widget(hud2, "light_home_openai.png")
    hud2.close()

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
    test_multi_provider_config_and_schemas()
    test_http_streaming_providers()
    test_gui_snapshots(app)
    print("\nALL SKYGLASS MULTI-PROVIDER, BACKGROUND & VOICE TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
