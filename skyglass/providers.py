"""Multi-provider streaming computer-use engines via lightweight httpx (zero extra SDKs)."""
from __future__ import annotations

import base64
import json
import threading
import time
from typing import Any

import httpx

from skyglass.capture import ScreenCapturer
from skyglass.config import PROVIDERS
from skyglass.controller import PCController
from skyglass.engines import (
    EngineEvent,
    EventCallback,
    _UI_SETTLE_FAST,
    _UI_SETTLE_SLOW,
    _summarize_tool_call,
    discover_models,
    format_ms,
)
from skyglass.fastpath import match_fast_action
from skyglass.tools import build_anthropic_tools, build_openai_tools, build_system_prompt

_ANTHROPIC_VERSION = "2023-06-01"
_TRANSIENT_STATUSES = {429, 500, 502, 503, 504}


def _normalize_base_url(provider: str, base_url: str) -> str:
    default_url = str(PROVIDERS.get(provider, {}).get("default_base_url", ""))
    url = (base_url or default_url).strip().rstrip("/")
    return url


def _openai_headers(provider: str, api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if provider == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/arkin-cyber/SkyGlass"
        headers["X-Title"] = "Skyglass"
    return headers


def _anthropic_headers(api_key: str) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": _ANTHROPIC_VERSION,
    }


def _extract_http_error(resp: httpx.Response) -> str:
    try:
        body = resp.read().decode("utf-8", errors="replace")
    except Exception:
        body = ""
    msg = body.strip()
    if msg:
        try:
            parsed = json.loads(msg)
            if isinstance(parsed, dict):
                err = parsed.get("error")
                if isinstance(err, dict) and err.get("message"):
                    msg = str(err["message"])
                elif isinstance(err, str) and err:
                    msg = err
                elif parsed.get("message"):
                    msg = str(parsed["message"])
        except Exception:
            pass
    if not msg:
        msg = f"HTTP {resp.status_code} {resp.reason_phrase}"
    else:
        msg = f"HTTP {resp.status_code}: {msg}"
    return msg[:297] + "…" if len(msg) > 300 else msg


def _safe_json_loads(raw: str) -> dict[str, Any]:
    s = (raw or "").strip()
    if not s:
        return {}
    try:
        val = json.loads(s)
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _rank_vision_models(provider: str, names: list[str]) -> list[str]:
    def _score(n: str) -> tuple[int, str]:
        l = n.lower()
        if provider == "openai":
            if "gpt-4o-mini" in l:
                return (0, n)
            if "gpt-4.1-mini" in l or "gpt-5-mini" in l:
                return (1, n)
            if "gpt-4o" in l or "gpt-4.1" in l or "gpt-5" in l:
                return (2, n)
            return (4, n)
        if provider == "anthropic":
            if "sonnet" in l:
                return (0, n)
            if "haiku" in l:
                return (1, n)
            if "opus" in l:
                return (2, n)
            return (3, n)
        if any(k in l for k in ("llama-4-scout", "llama-4-maverick", "qwen2.5vl", "qwen2.5-vl", "gpt-4o-mini", "claude-sonnet")):
            return (0, n)
        if any(k in l for k in ("vision", "-vl", "vl-", "gpt-4o", "gpt-4.1", "claude", "gemini", "pixtral", "llava")):
            return (1, n)
        return (3, n)

    return sorted(dict.fromkeys(names), key=_score)


def discover_provider_models(
    provider: str,
    api_key: str,
    base_url: str = "",
    *,
    http_client: httpx.Client | None = None,
) -> tuple[bool, str, list[str], list[str]]:
    """Validate credentials/endpoint and return (ok, status_msg, agent_models, live_models)."""
    pid = provider if provider in PROVIDERS else "gemini"
    meta = PROVIDERS[pid]
    key = (api_key or "").strip()

    if pid == "gemini":
        return discover_models(key)

    if meta.get("needs_key", True) and not key:
        return False, f"Enter a {meta['label']} API key first.", [], []

    base = _normalize_base_url(pid, base_url)
    if not base:
        return False, f"Enter a base URL for {meta['label']} first.", [], []

    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=httpx.Timeout(15.0, connect=8.0))
    try:
        if pid == "anthropic":
            resp = client.get(f"{base}/models", headers=_anthropic_headers(key))
            if resp.status_code >= 400:
                return False, f"Connection failed: {_extract_http_error(resp)}", [], []
            data = resp.json()
            raw_ids = [str(m.get("id", "")) for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]
            models = _rank_vision_models(pid, raw_ids)
        else:
            resp = client.get(f"{base}/models", headers=_openai_headers(pid, key))
            if resp.status_code >= 400:
                return False, f"Connection failed: {_extract_http_error(resp)}", [], []
            data = resp.json()
            items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
            skip_tokens = ("whisper", "tts-", "embedding", "embed", "dall-e", "gpt-image", "moderation", "babbage", "davinci", "audio-preview")
            raw_ids = []
            for m in (items or []):
                if not isinstance(m, dict):
                    continue
                mid = str(m.get("id") or m.get("name") or "")
                if not mid:
                    continue
                low = mid.lower()
                if any(tok in low for tok in skip_tokens):
                    continue
                raw_ids.append(mid)
            models = _rank_vision_models(pid, raw_ids)

        if not models:
            default_m = str(meta.get("default_model", ""))
            if default_m:
                return True, f"Connected • no models listed (using {default_m}).", [default_m], []
            return False, f"Connected to {meta['label']}, but no models were returned.", [], []
        return True, f"Connected • {len(models)} models ready on {meta['label']}.", models, []
    except Exception as exc:
        msg = str(exc)
        if len(msg) > 220:
            msg = msg[:217] + "…"
        return False, f"{meta['label']} test failed: {msg}", [], []
    finally:
        if owns_client:
            client.close()


def transcribe_audio_openai_compat(
    base_url: str,
    api_key: str,
    wav_bytes: bytes,
    provider: str = "openai",
    *,
    http_client: httpx.Client | None = None,
) -> tuple[bool, str]:
    """Transcribe WAV audio via /audio/transcriptions (supported by OpenAI and Groq)."""
    base = _normalize_base_url(provider, base_url)
    model = "whisper-large-v3-turbo" if provider == "groq" else "whisper-1"
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    owns_client = http_client is None
    client = http_client or httpx.Client(timeout=httpx.Timeout(30.0, connect=8.0))
    try:
        resp = client.post(
            f"{base}/audio/transcriptions",
            headers=headers,
            data={"model": model, "response_format": "json"},
            files={"file": ("command.wav", wav_bytes, "audio/wav")},
        )
        if resp.status_code >= 400:
            return False, f"Voice transcription failed: {_extract_http_error(resp)}"
        payload = resp.json()
        text = str(payload.get("text", "")).strip()
        if not text:
            return False, "No speech detected in the recording."
        return True, text
    except Exception as exc:
        msg = str(exc)
        return False, f"Voice transcription failed: {msg[:220]}"
    finally:
        if owns_client:
            client.close()


class _BaseHttpEngine:
    """Shared lifecycle, fast-path, action execution, and tool summarization for HTTP engines."""

    def __init__(
        self,
        provider: str,
        api_key: str,
        model: str,
        base_url: str,
        capturer: ScreenCapturer,
        controller: PCController,
        emit: EventCallback,
        *,
        mode: str = "do",
        speed_profile: str = "lightning",
        max_steps: int = 25,
        agent_frame_width: int = 896,
        jpeg_quality: int = 54,
        custom_instructions: str = "",
        http_client: httpx.Client | None = None,
    ) -> None:
        self.provider = provider
        self.provider_label = str(PROVIDERS.get(provider, {}).get("label", provider))
        self.api_key = (api_key or "").strip()
        self.model = (model or "").strip()
        self.base_url = _normalize_base_url(provider, base_url)
        self.capturer = capturer
        self.controller = controller
        self.emit = emit
        self.mode = mode
        self.speed_profile = speed_profile
        self.max_steps = max_steps
        self.agent_frame_width = agent_frame_width
        self.jpeg_quality = jpeg_quality
        self.custom_instructions = custom_instructions
        self._http_client = http_client
        self._thread: threading.Thread | None = None
        self._running = False

    @property
    def running(self) -> bool:
        return self._running

    def start(self, prompt: str, audio_wav: bytes | None = None) -> None:
        if self._running:
            return
        self.controller.reset_run()
        self._running = True
        self._thread = threading.Thread(target=self._run, args=(prompt, audio_wav), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.controller.request_stop()

    def _keep_last_images(self) -> int:
        return 1 if self.speed_profile == "lightning" else (2 if self.speed_profile == "turbo" else 3)

    def _run_fastpath(self, prompt: str, run_t0: float) -> bool:
        if self.mode != "do":
            return False
        fast = match_fast_action(prompt)
        if fast is None:
            return False
        f_tool, f_args, f_label, f_done = fast
        self.emit(EngineEvent("status", f"{f_label} (instant)…"))
        act_t0 = time.perf_counter()
        result = self.controller.execute(f_tool, f_args)
        act_ms = (time.perf_counter() - act_t0) * 1000.0
        total_ms = (time.perf_counter() - run_t0) * 1000.0
        self.emit(
            EngineEvent(
                "action",
                f_label,
                meta={"tool": f_tool, "args": f_args, "result": result, "ok": bool(result.get("ok", False)), "ms": act_ms, "fastpath": True},
            )
        )
        self.emit(EngineEvent("done", f_done if result.get("ok") else str(result.get("error", "Failed.")), meta={"ms": total_ms, "fastpath": True}))
        return True

    def _execute_tool_batch(
        self,
        calls: list[tuple[str, str, dict[str, Any]]],
        *,
        run_t0: float,
        first_chunk_ms: float | None,
        is_voice: bool,
    ) -> tuple[list[tuple[str, str, dict[str, Any]]], bool, float]:
        """Execute regular tools first, then handle done/ask_user cleanly."""
        results: list[tuple[str, str, dict[str, Any]]] = []
        control_calls: list[tuple[str, dict[str, Any]]] = []
        settle_s = 0.0

        for call_id, name, raw_args in calls:
            if self.controller.stopped:
                break
            args = dict(raw_args or {})
            if name in ("done", "ask_user"):
                control_calls.append((name, args))
                continue
            intent = str(args.pop("intent", "") or "").strip()
            if name in _UI_SETTLE_SLOW:
                settle_s = max(settle_s, 0.16)
            elif name in _UI_SETTLE_FAST:
                settle_s = max(settle_s, 0.05)

            label = intent or _summarize_tool_call(name, args)
            self.emit(EngineEvent("status", label))
            act_t0 = time.perf_counter()
            result = self.controller.execute(name, args)
            act_ms = (time.perf_counter() - act_t0) * 1000.0
            self.emit(
                EngineEvent(
                    "action",
                    label,
                    meta={
                        "tool": name,
                        "args": args,
                        "result": result,
                        "ok": bool(result.get("ok", False)),
                        "ms": act_ms,
                        "ttft_ms": first_chunk_ms,
                    },
                )
            )
            results.append((call_id, name, result))

        finished = False
        if not self.controller.stopped:
            for name, args in control_calls:
                if name == "done":
                    total_ms = (time.perf_counter() - run_t0) * 1000.0
                    summary = str(args.get("summary", "Done."))
                    self.emit(EngineEvent("done", summary, meta={"ms": total_ms, "voice": is_voice, "speak": summary if is_voice else ""}))
                    finished = True
                    break
                if name == "ask_user":
                    question = str(args.get("question", "Could you clarify?"))
                    self.emit(EngineEvent("ask", question))
                    finished = True
                    break
        return results, finished, settle_s

    def _run(self, prompt: str, audio_wav: bytes | None = None) -> None:
        raise NotImplementedError


class OpenAICompatEngine(_BaseHttpEngine):
    """Streaming vision + tool-calling engine for OpenAI, OpenRouter, Groq, Ollama, and custom APIs."""

    def _run(self, prompt: str, audio_wav: bytes | None = None) -> None:
        run_t0 = time.perf_counter()
        owns_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=httpx.Timeout(60.0, connect=10.0))
        try:
            is_voice = bool(audio_wav)
            if not self.model:
                self.emit(EngineEvent("error", f"Enter a model name for {self.provider_label} in Settings."))
                return

            if is_voice:
                if not PROVIDERS.get(self.provider, {}).get("supports_stt"):
                    self.emit(
                        EngineEvent(
                            "error",
                            f"{self.provider_label} has no built-in speech-to-text endpoint. "
                            "Type your request, or switch to Gemini, OpenAI, or Groq for Quick Voice Command.",
                        )
                    )
                    return
                self.emit(EngineEvent("status", "Transcribing voice…"))
                ok, transcript = transcribe_audio_openai_compat(
                    self.base_url, self.api_key, audio_wav or b"", self.provider, http_client=client
                )
                if not ok:
                    self.emit(EngineEvent("error", transcript))
                    return
                prompt = transcript
                self.emit(EngineEvent("user", f"🎙 {prompt}", meta={"voice": True}))
            else:
                self.emit(EngineEvent("user", prompt, meta={"voice": False}))

            # 0 ms local fast-path for unambiguous single commands
            if self._run_fastpath(prompt, run_t0):
                return

            sys_prompt = build_system_prompt(
                self.mode,
                live=False,
                custom_instructions=self.custom_instructions,
                provider_label=self.provider_label,
            )
            tools = build_openai_tools(self.mode, include_done=True)
            headers = _openai_headers(self.provider, self.api_key)

            cap_t0 = time.perf_counter()
            frame = self.capturer.capture(max_width=self.agent_frame_width, quality=self.jpeg_quality)
            cap_ms = (time.perf_counter() - cap_t0) * 1000.0
            self.emit(EngineEvent("status", f"Thinking ({format_ms(cap_ms)} capture)…"))

            b64_img = base64.b64encode(frame.jpeg_bytes).decode("ascii")
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": sys_prompt},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                f"User request: {prompt}\n"
                                f"Active window: {frame.active_window or 'Unknown'}\n"
                                f"Display: {frame.monitor.width}x{frame.monitor.height} (coords 0..1000)."
                            ),
                        },
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"},
                        },
                    ],
                },
            ]

            for step in range(1, self.max_steps + 1):
                if self.controller.stopped:
                    self.emit(EngineEvent("status", "Stopped"))
                    return

                step_t0 = time.perf_counter()
                text, tool_calls, first_chunk_ms = self._stream_turn(client, headers, messages, tools, step_t0)
                llm_ms = (time.perf_counter() - step_t0) * 1000.0

                if self.controller.stopped:
                    self.emit(EngineEvent("status", "Stopped"))
                    return

                if not text and not tool_calls:
                    self.emit(EngineEvent("error", f"{self.provider_label} returned an empty response."))
                    return

                assistant_msg: dict[str, Any] = {"role": "assistant", "content": text or None}
                if tool_calls:
                    assistant_msg["tool_calls"] = [
                        {
                            "id": cid,
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(args)},
                        }
                        for cid, name, args in tool_calls
                    ]
                messages.append(assistant_msg)

                if text.strip():
                    self.emit(EngineEvent("assistant", text.strip(), meta={"ms": llm_ms}))

                if not tool_calls:
                    total_ms = (time.perf_counter() - run_t0) * 1000.0
                    spoken_fallback = text.strip() if is_voice else ""
                    self.emit(EngineEvent("done", f"Finished in {format_ms(total_ms)}.", meta={"ms": total_ms, "voice": is_voice, "speak": spoken_fallback}))
                    return

                results, finished, settle_s = self._execute_tool_batch(
                    tool_calls, run_t0=run_t0, first_chunk_ms=first_chunk_ms, is_voice=is_voice
                )
                if finished or self.controller.stopped:
                    if self.controller.stopped and not finished:
                        self.emit(EngineEvent("status", "Stopped"))
                    return

                for cid, _name, res in results:
                    messages.append({"role": "tool", "tool_call_id": cid, "content": json.dumps(res)})

                if settle_s > 0:
                    time.sleep(settle_s)
                frame = self.capturer.capture(max_width=self.agent_frame_width, quality=self.jpeg_quality)
                b64_img = base64.b64encode(frame.jpeg_bytes).decode("ascii")
                messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": f"Step {step} done ({format_ms(llm_ms)} model). Active window: {frame.active_window or 'Unknown'}.",
                            },
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"},
                            },
                        ],
                    }
                )
                _trim_openai_images(messages, keep_last_images=self._keep_last_images())

            total_ms = (time.perf_counter() - run_t0) * 1000.0
            self.emit(EngineEvent("done", f"Stopped after {self.max_steps} steps ({format_ms(total_ms)}).", meta={"ms": total_ms}))
        except Exception as exc:
            msg = str(exc)
            if len(msg) > 300:
                msg = msg[:297] + "…"
            self.emit(EngineEvent("error", msg))
        finally:
            if owns_client:
                client.close()
            self._running = False

    def _stream_turn(
        self,
        client: httpx.Client,
        headers: dict[str, str],
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        step_t0: float,
    ) -> tuple[str, list[tuple[str, str, dict[str, Any]]], float | None]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0.05 if self.speed_profile == "lightning" else (0.1 if self.speed_profile == "turbo" else 0.2),
            "stream": True,
        }
        url = f"{self.base_url}/chat/completions"
        last_err = ""

        for attempt in range(3):
            if self.controller.stopped:
                raise RuntimeError("Stopped by user")
            text_parts: list[str] = []
            calls_by_idx: dict[int, dict[str, str]] = {}
            first_chunk_ms: float | None = None

            with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    last_err = _extract_http_error(resp)
                    if resp.status_code in _TRANSIENT_STATUSES and attempt < 2:
                        self.emit(EngineEvent("status", f"Retrying API ({attempt + 2}/3)…"))
                        time.sleep(0.5 * (attempt + 1))
                        continue
                    raise RuntimeError(last_err)

                ctype = (resp.headers.get("content-type") or "").lower()
                if "event-stream" not in ctype:
                    raw = resp.read().decode("utf-8", errors="replace")
                    first_chunk_ms = (time.perf_counter() - step_t0) * 1000.0
                    parsed = json.loads(raw)
                    msg = ((parsed.get("choices") or [{}])[0].get("message") or {})
                    txt = msg.get("content") or ""
                    out_calls: list[tuple[str, str, dict[str, Any]]] = []
                    for i, tc in enumerate(msg.get("tool_calls") or []):
                        fn = tc.get("function") or {}
                        out_calls.append(
                            (
                                str(tc.get("id") or f"call_{i}"),
                                str(fn.get("name") or ""),
                                _safe_json_loads(str(fn.get("arguments") or "")),
                            )
                        )
                    return str(txt), out_calls, first_chunk_ms

                for line in resp.iter_lines():
                    if self.controller.stopped:
                        break
                    if not line:
                        continue
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    if first_chunk_ms is None:
                        first_chunk_ms = (time.perf_counter() - step_t0) * 1000.0
                    try:
                        chunk = json.loads(data_str)
                    except Exception:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content_piece = delta.get("content")
                    if isinstance(content_piece, str) and content_piece:
                        text_parts.append(content_piece)
                    for tc in (delta.get("tool_calls") or []):
                        idx = int(tc.get("index", 0))
                        slot = calls_by_idx.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                        if tc.get("id"):
                            slot["id"] = str(tc["id"])
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            slot["arguments"] += str(fn["arguments"])

            out_calls = []
            for idx in sorted(calls_by_idx):
                slot = calls_by_idx[idx]
                if not slot["name"]:
                    continue
                cid = slot["id"] or f"call_{idx}"
                out_calls.append((cid, slot["name"], _safe_json_loads(slot["arguments"])))
            return "".join(text_parts), out_calls, first_chunk_ms

        raise RuntimeError(last_err or f"{self.provider_label} request failed.")


def _trim_openai_images(messages: list[dict[str, Any]], keep_last_images: int = 1) -> None:
    locs: list[tuple[int, int]] = []
    for mi, msg in enumerate(messages):
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for pi, part in enumerate(content):
            if isinstance(part, dict) and part.get("type") == "image_url":
                locs.append((mi, pi))
    to_drop = locs[:-keep_last_images] if len(locs) > keep_last_images else []
    for mi, pi in reversed(to_drop):
        messages[mi]["content"][pi] = {"type": "text", "text": "[prev frame omitted]"}


class AnthropicEngine(_BaseHttpEngine):
    """Streaming vision + tool-calling engine for Anthropic Claude (/v1/messages)."""

    def _run(self, prompt: str, audio_wav: bytes | None = None) -> None:
        run_t0 = time.perf_counter()
        owns_client = self._http_client is None
        client = self._http_client or httpx.Client(timeout=httpx.Timeout(60.0, connect=10.0))
        try:
            if audio_wav:
                self.emit(
                    EngineEvent(
                        "error",
                        "Anthropic Claude has no built-in speech-to-text endpoint. "
                        "Type your request, or switch to Gemini, OpenAI, or Groq for Quick Voice Command.",
                    )
                )
                return

            self.emit(EngineEvent("user", prompt, meta={"voice": False}))
            if self._run_fastpath(prompt, run_t0):
                return

            sys_prompt = build_system_prompt(
                self.mode,
                live=False,
                custom_instructions=self.custom_instructions,
                provider_label=self.provider_label,
            )
            tools = build_anthropic_tools(self.mode, include_done=True)
            headers = _anthropic_headers(self.api_key)

            cap_t0 = time.perf_counter()
            frame = self.capturer.capture(max_width=self.agent_frame_width, quality=self.jpeg_quality)
            cap_ms = (time.perf_counter() - cap_t0) * 1000.0
            self.emit(EngineEvent("status", f"Thinking ({format_ms(cap_ms)} capture)…"))

            b64_img = base64.b64encode(frame.jpeg_bytes).decode("ascii")
            messages: list[dict[str, Any]] = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": "image/jpeg", "data": b64_img},
                        },
                        {
                            "type": "text",
                            "text": (
                                f"User request: {prompt}\n"
                                f"Active window: {frame.active_window or 'Unknown'}\n"
                                f"Display: {frame.monitor.width}x{frame.monitor.height} (coords 0..1000)."
                            ),
                        },
                    ],
                }
            ]

            for step in range(1, self.max_steps + 1):
                if self.controller.stopped:
                    self.emit(EngineEvent("status", "Stopped"))
                    return

                step_t0 = time.perf_counter()
                blocks, text, tool_calls, first_chunk_ms = self._stream_turn(
                    client, headers, sys_prompt, messages, tools, step_t0
                )
                llm_ms = (time.perf_counter() - step_t0) * 1000.0

                if self.controller.stopped:
                    self.emit(EngineEvent("status", "Stopped"))
                    return

                if not blocks:
                    self.emit(EngineEvent("error", "Anthropic returned an empty response."))
                    return

                messages.append({"role": "assistant", "content": blocks})

                if text.strip():
                    self.emit(EngineEvent("assistant", text.strip(), meta={"ms": llm_ms}))

                if not tool_calls:
                    total_ms = (time.perf_counter() - run_t0) * 1000.0
                    self.emit(EngineEvent("done", f"Finished in {format_ms(total_ms)}.", meta={"ms": total_ms}))
                    return

                results, finished, settle_s = self._execute_tool_batch(
                    tool_calls, run_t0=run_t0, first_chunk_ms=first_chunk_ms, is_voice=False
                )
                if finished or self.controller.stopped:
                    if self.controller.stopped and not finished:
                        self.emit(EngineEvent("status", "Stopped"))
                    return

                if settle_s > 0:
                    time.sleep(settle_s)
                frame = self.capturer.capture(max_width=self.agent_frame_width, quality=self.jpeg_quality)
                b64_img = base64.b64encode(frame.jpeg_bytes).decode("ascii")
                next_content: list[dict[str, Any]] = [
                    {"type": "tool_result", "tool_use_id": cid, "content": json.dumps(res)}
                    for cid, _name, res in results
                ]
                next_content.append(
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/jpeg", "data": b64_img},
                    }
                )
                next_content.append(
                    {
                        "type": "text",
                        "text": f"Step {step} done ({format_ms(llm_ms)} model). Active window: {frame.active_window or 'Unknown'}.",
                    }
                )
                messages.append({"role": "user", "content": next_content})
                _trim_anthropic_images(messages, keep_last_images=self._keep_last_images())

            total_ms = (time.perf_counter() - run_t0) * 1000.0
            self.emit(EngineEvent("done", f"Stopped after {self.max_steps} steps ({format_ms(total_ms)}).", meta={"ms": total_ms}))
        except Exception as exc:
            msg = str(exc)
            if len(msg) > 300:
                msg = msg[:297] + "…"
            self.emit(EngineEvent("error", msg))
        finally:
            if owns_client:
                client.close()
            self._running = False

    def _stream_turn(
        self,
        client: httpx.Client,
        headers: dict[str, str],
        sys_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        step_t0: float,
    ) -> tuple[list[dict[str, Any]], str, list[tuple[str, str, dict[str, Any]]], float | None]:
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 1024,
            "system": sys_prompt,
            "tools": tools,
            "messages": messages,
            "temperature": 0.05 if self.speed_profile == "lightning" else (0.1 if self.speed_profile == "turbo" else 0.2),
            "stream": True,
        }
        url = f"{self.base_url}/messages"
        last_err = ""

        for attempt in range(3):
            if self.controller.stopped:
                raise RuntimeError("Stopped by user")
            blocks_by_idx: dict[int, dict[str, Any]] = {}
            json_bufs: dict[int, str] = {}
            first_chunk_ms: float | None = None

            with client.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code >= 400:
                    last_err = _extract_http_error(resp)
                    if resp.status_code in _TRANSIENT_STATUSES and attempt < 2:
                        self.emit(EngineEvent("status", f"Retrying API ({attempt + 2}/3)…"))
                        time.sleep(0.5 * (attempt + 1))
                        continue
                    raise RuntimeError(last_err)

                ctype = (resp.headers.get("content-type") or "").lower()
                if "event-stream" not in ctype:
                    raw = resp.read().decode("utf-8", errors="replace")
                    first_chunk_ms = (time.perf_counter() - step_t0) * 1000.0
                    parsed = json.loads(raw)
                    blocks = list(parsed.get("content") or [])
                    text_out = "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
                    tool_out = [
                        (str(b.get("id") or f"toolu_{i}"), str(b.get("name") or ""), dict(b.get("input") or {}))
                        for i, b in enumerate(blocks)
                        if b.get("type") == "tool_use"
                    ]
                    return blocks, text_out, tool_out, first_chunk_ms

                for line in resp.iter_lines():
                    if self.controller.stopped:
                        break
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    if first_chunk_ms is None:
                        first_chunk_ms = (time.perf_counter() - step_t0) * 1000.0
                    try:
                        ev = json.loads(data_str)
                    except Exception:
                        continue
                    etype = ev.get("type")
                    if etype == "content_block_start":
                        idx = int(ev.get("index", 0))
                        blk = dict(ev.get("content_block") or {})
                        blocks_by_idx[idx] = blk
                        if blk.get("type") == "tool_use":
                            json_bufs[idx] = ""
                    elif etype == "content_block_delta":
                        idx = int(ev.get("index", 0))
                        delta = ev.get("delta") or {}
                        dtype = delta.get("type")
                        blk = blocks_by_idx.get(idx)
                        if not blk:
                            continue
                        if dtype == "text_delta":
                            blk["text"] = str(blk.get("text", "")) + str(delta.get("text", ""))
                        elif dtype == "input_json_delta":
                            json_bufs[idx] = json_bufs.get(idx, "") + str(delta.get("partial_json", ""))
                    elif etype == "error":
                        err_obj = ev.get("error") or {}
                        err_msg = str(err_obj.get("message") or err_obj or "Streaming error")
                        raise RuntimeError(err_msg)
                    elif etype == "content_block_stop":
                        idx = int(ev.get("index", 0))
                        blk = blocks_by_idx.get(idx)
                        if blk and blk.get("type") == "tool_use" and idx in json_bufs:
                            raw_j = json_bufs.pop(idx).strip()
                            if raw_j:
                                blk["input"] = _safe_json_loads(raw_j)
                            elif "input" not in blk:
                                blk["input"] = {}

            for idx, raw_j in list(json_bufs.items()):
                blk = blocks_by_idx.get(idx)
                if blk and blk.get("type") == "tool_use" and raw_j.strip():
                    blk["input"] = _safe_json_loads(raw_j)

            blocks = [blocks_by_idx[i] for i in sorted(blocks_by_idx)]
            text_out = "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
            tool_out = []
            for i, b in enumerate(blocks):
                if b.get("type") == "tool_use" and b.get("name"):
                    inp = b.get("input")
                    tool_out.append((str(b.get("id") or f"toolu_{i}"), str(b["name"]), inp if isinstance(inp, dict) else {}))
            return blocks, text_out, tool_out, first_chunk_ms

        raise RuntimeError(last_err or "Anthropic request failed.")


def _trim_anthropic_images(messages: list[dict[str, Any]], keep_last_images: int = 1) -> None:
    locs: list[tuple[int, int]] = []
    for mi, msg in enumerate(messages):
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for pi, part in enumerate(content):
            if isinstance(part, dict) and part.get("type") == "image":
                locs.append((mi, pi))
    to_drop = locs[:-keep_last_images] if len(locs) > keep_last_images else []
    for mi, pi in reversed(to_drop):
        messages[mi]["content"][pi] = {"type": "text", "text": "[prev frame omitted]"}
