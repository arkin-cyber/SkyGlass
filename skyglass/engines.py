"""Dual high-speed Gemini engines: Live streaming + Turbo Vision Agent loop."""
from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from google import genai
from google.genai import types

from skyglass.audio import LiveAudioIO
from skyglass.capture import ScreenCapturer, frames_similar
from skyglass.controller import PCController
from skyglass.fastpath import match_fast_action
from skyglass.tools import build_system_prompt, build_tools


# Cache models that reject thinking_config / media_resolution so we never waste a retry twice
_NO_THINKING_LEVEL: set[str] = set()
_NO_THINKING_BUDGET: set[str] = set()
_NO_MEDIA_RES: set[str] = set()
_NO_LIVE_SPEED_EXTRAS: set[str] = set()

# Tools that mutate visible app UI and warrant a short frame settle
_UI_SETTLE_SLOW = {"open_app", "focus_window"}
_UI_SETTLE_FAST = {"click", "double_click", "right_click", "drag", "scroll", "type_text", "press_key", "hotkey"}


@dataclass
class EngineEvent:
    """Structured event pushed to the PyQt6 HUD."""
    kind: str  # "status" | "user" | "assistant" | "action" | "error" | "done" | "ask" | "mic_level" | "live_state"
    text: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


EventCallback = Callable[[EngineEvent], None]


def format_ms(ms: float) -> str:
    if ms < 1000:
        return f"{int(round(ms))} ms"
    return f"{ms / 1000.0:.2f} s"


def _build_speed_config(model: str, speed_profile: str, sys_prompt: str, tools: list[types.Tool]) -> types.GenerateContentConfig:
    low = model.lower()
    kwargs: dict[str, Any] = {
        "system_instruction": sys_prompt,
        "tools": tools,
        "temperature": 0.05 if speed_profile == "lightning" else (0.1 if speed_profile == "turbo" else 0.2),
    }

    # Lower thinking latency dramatically on lightning / turbo / balanced
    if speed_profile in ("lightning", "turbo"):
        if ("2.5-" in low) and model not in _NO_THINKING_BUDGET and "pro" not in low:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        elif ("3." in low or "3-" in low or "4-" in low or "helium" in low or "hydrogen" in low or "neon" in low) and model not in _NO_THINKING_LEVEL:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=types.ThinkingLevel.MINIMAL)
        if model not in _NO_MEDIA_RES:
            kwargs["media_resolution"] = (
                types.MediaResolution.MEDIA_RESOLUTION_LOW
                if speed_profile == "lightning"
                else types.MediaResolution.MEDIA_RESOLUTION_MEDIUM
            )
    elif speed_profile == "balanced":
        if ("3." in low or "3-" in low or "4-" in low or "helium" in low or "hydrogen" in low or "neon" in low) and model not in _NO_THINKING_LEVEL:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)

    return types.GenerateContentConfig(**kwargs)


def discover_models(api_key: str) -> tuple[bool, str, list[str], list[str]]:
    """Validate API key and discover clean, speed-ranked Agent and Live Gemini models."""
    api_key = (api_key or "").strip()
    if not api_key:
        return False, "Enter a Gemini API key first.", [], []
    try:
        client = genai.Client(api_key=api_key)
        agent_models: list[str] = []
        live_models: list[str] = []
        skip_tokens = ("embedding", "imagen", "veo", "tts", "transcribe", "nano-banana", "robotics", "-image")
        for m in client.models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "")
            if not name or "gemini" not in name.lower():
                continue
            low = name.lower()
            if any(tok in low for tok in skip_tokens):
                continue
            actions = [str(a).lower() for a in (getattr(m, "supported_actions", None) or getattr(m, "supported_generation_methods", None) or [])]
            if "live" in low or "native-audio" in low or any("bidigenerate" in a for a in actions):
                live_models.append(name)
            elif not actions or any("generatecontent" in a for a in actions):
                agent_models.append(name)

        def _agent_rank(n: str) -> tuple[int, str]:
            l = n.lower()
            if "3.5-flash-lite" in l or "4-hydrogen" in l or "4-helium" in l or "gemini-helium" == l:
                return (0, n)
            if "flash-lite" in l or "4-neon" in l:
                return (1, n)
            if "3.8-flash" in l or "3.7-flash" in l or "3.6-flash" in l or "3.5-flash" in l:
                return (2, n)
            if "2.5-flash" in l:
                return (3, n)
            if "4-" in l or "3-" in l:
                return (4, n)
            return (5, n)

        def _live_rank(n: str) -> tuple[int, str]:
            l = n.lower()
            if "gemini-live-1" == l:
                return (0, n)
            if "gemini-4-live" == l:
                return (1, n)
            if "3.8-live" in l or "duplex" in l:
                return (2, n)
            return (3, n)

        agent_models = sorted(dict.fromkeys(agent_models), key=_agent_rank)
        live_models = sorted(dict.fromkeys(live_models), key=_live_rank)
        if not agent_models and not live_models:
            return False, "Connected, but no Gemini models were returned for this key.", [], []
        return True, f"Connected • {len(agent_models)} agent & {len(live_models)} live models ready.", agent_models, live_models
    except Exception as exc:
        msg = str(exc)
        if len(msg) > 220:
            msg = msg[:217] + "…"
        return False, f"Key test failed: {msg}", [], []


class AgentEngine:
    """Turbo multi-step visual computer-use loop using warm genai.Client & minimal thinking."""

    def __init__(
        self,
        api_key: str,
        model: str,
        capturer: ScreenCapturer,
        controller: PCController,
        emit: EventCallback,
        *,
        mode: str = "do",
        speed_profile: str = "turbo",
        max_steps: int = 25,
        agent_frame_width: int = 1088,
        jpeg_quality: int = 62,
        custom_instructions: str = "",
        client: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.capturer = capturer
        self.controller = controller
        self.emit = emit
        self.mode = mode
        self.speed_profile = speed_profile
        self.max_steps = max_steps
        self.agent_frame_width = agent_frame_width
        self.jpeg_quality = jpeg_quality
        self.custom_instructions = custom_instructions
        self._client = client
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

    def _run(self, prompt: str, audio_wav: bytes | None = None) -> None:
        run_t0 = time.perf_counter()
        try:
            is_voice = bool(audio_wav)
            self.emit(EngineEvent("user", "Spoken voice command" if is_voice else prompt, meta={"voice": is_voice}))

            # 0 ms local fast-path for single unambiguous commands (no LLM round-trip!)
            if self.mode == "do" and not is_voice:
                fast = match_fast_action(prompt)
                if fast is not None:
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
                    return

            client = self._client or genai.Client(api_key=self.api_key)
            tools = build_tools(self.mode, include_done=True)
            sys_prompt = build_system_prompt(self.mode, live=False, custom_instructions=self.custom_instructions)
            config = _build_speed_config(self.model, self.speed_profile, sys_prompt, tools)

            cap_t0 = time.perf_counter()
            frame = self.capturer.capture(max_width=self.agent_frame_width, quality=self.jpeg_quality)
            cap_ms = (time.perf_counter() - cap_t0) * 1000.0
            self.emit(EngineEvent("status", f"Thinking ({format_ms(cap_ms)} capture)…"))

            user_parts: list[types.Part] = []
            if audio_wav:
                user_parts.append(
                    types.Part.from_text(
                        text=(
                            "Listen to the user's spoken request in the audio clip and immediately fulfill it on this Windows screen. "
                            f"Active window: {frame.active_window or 'Unknown'}. Display: {frame.monitor.width}x{frame.monitor.height} (coords 0..1000)."
                        )
                    )
                )
                user_parts.append(types.Part.from_bytes(data=audio_wav, mime_type="audio/wav"))
            else:
                user_parts.append(
                    types.Part.from_text(
                        text=f"User request: {prompt}\nActive window: {frame.active_window or 'Unknown'}\nDisplay: {frame.monitor.width}x{frame.monitor.height} (coords 0..1000)."
                    )
                )
            user_parts.append(types.Part.from_bytes(data=frame.jpeg_bytes, mime_type="image/jpeg"))
            contents: list[types.Content] = [types.Content(role="user", parts=user_parts)]

            for step in range(1, self.max_steps + 1):
                if self.controller.stopped:
                    self.emit(EngineEvent("status", "Stopped"))
                    return

                step_t0 = time.perf_counter()
                model_parts, executed_calls, response_parts, finished, settle_s, text_parts, config, llm_ms = (
                    self._stream_turn(
                        client,
                        contents,
                        config,
                        sys_prompt,
                        tools,
                        step_t0=step_t0,
                        run_t0=run_t0,
                        is_voice=is_voice,
                    )
                )
                if self.controller.stopped:
                    self.emit(EngineEvent("status", "Stopped"))
                    return

                if not model_parts:
                    self.emit(EngineEvent("error", "Model returned an empty response."))
                    return

                contents.append(types.Content(role="model", parts=model_parts))

                if text_parts:
                    joined = "\n".join(t.strip() for t in text_parts if t.strip())
                    if joined:
                        self.emit(EngineEvent("assistant", joined, meta={"ms": llm_ms}))

                if finished:
                    return

                if not executed_calls:
                    total_ms = (time.perf_counter() - run_t0) * 1000.0
                    spoken_fallback = "\n".join(t.strip() for t in text_parts if t.strip()) if (text_parts and is_voice) else ""
                    self.emit(EngineEvent("done", f"Finished in {format_ms(total_ms)}.", meta={"ms": total_ms, "voice": is_voice, "speak": spoken_fallback}))
                    return

                if settle_s > 0:
                    time.sleep(settle_s)
                frame = self.capturer.capture(max_width=self.agent_frame_width, quality=self.jpeg_quality)
                response_parts.append(
                    types.Part.from_text(
                        text=f"Step {step} done ({format_ms(llm_ms)} model). Active window: {frame.active_window or 'Unknown'}."
                    )
                )
                response_parts.append(types.Part.from_bytes(data=frame.jpeg_bytes, mime_type="image/jpeg"))
                contents.append(types.Content(role="user", parts=response_parts))
                keep = 1 if self.speed_profile == "lightning" else (2 if self.speed_profile == "turbo" else 3)
                _trim_old_images(contents, keep_last_images=keep)

            total_ms = (time.perf_counter() - run_t0) * 1000.0
            self.emit(EngineEvent("done", f"Stopped after {self.max_steps} steps ({format_ms(total_ms)}).", meta={"ms": total_ms}))
        except Exception as exc:
            msg = str(exc)
            if len(msg) > 300:
                msg = msg[:297] + "…"
            self.emit(EngineEvent("error", msg))
        finally:
            self._running = False

    def _stream_turn(
        self,
        client: Any,
        contents: list[Any],
        config: types.GenerateContentConfig,
        sys_prompt: str,
        tools: list[types.Tool],
        *,
        step_t0: float,
        run_t0: float,
        is_voice: bool,
    ) -> tuple[list[Any], int, list[types.Part], bool, float, list[str], types.GenerateContentConfig, float]:
        """Stream response and execute every tool call immediately as its chunk arrives."""
        has_stream = hasattr(client.models, "generate_content_stream")
        last_exc: Exception | None = None

        for attempt in range(3):
            if self.controller.stopped:
                raise RuntimeError("Stopped by user")
            model_parts: list[Any] = []
            response_parts: list[types.Part] = []
            text_parts: list[str] = []
            executed = 0
            finished = False
            settle_s = 0.0
            first_chunk_ms: float | None = None
            try:
                stream = (
                    client.models.generate_content_stream(model=self.model, contents=contents, config=config)
                    if has_stream
                    else [client.models.generate_content(model=self.model, contents=contents, config=config)]
                )
                for chunk in stream:
                    if first_chunk_ms is None:
                        first_chunk_ms = (time.perf_counter() - step_t0) * 1000.0
                    if self.controller.stopped:
                        break
                    cands = getattr(chunk, "candidates", None) or []
                    if not cands or not getattr(cands[0], "content", None):
                        continue
                    for part in (cands[0].content.parts or []):
                        model_parts.append(part)
                        txt = getattr(part, "text", None)
                        if txt:
                            text_parts.append(txt)
                        fc = getattr(part, "function_call", None)
                        if fc is None:
                            continue
                        name = getattr(fc, "name", "")
                        args = dict(getattr(fc, "args", None) or {})
                        intent = str(args.pop("intent", "") or "").strip()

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

                        if name in _UI_SETTLE_SLOW:
                            settle_s = max(settle_s, 0.16)
                        elif name in _UI_SETTLE_FAST:
                            settle_s = max(settle_s, 0.05)

                        label = intent or _summarize_tool_call(name, args)
                        self.emit(EngineEvent("status", label))
                        act_t0 = time.perf_counter()
                        result = self.controller.execute(name, args)
                        act_ms = (time.perf_counter() - act_t0) * 1000.0
                        executed += 1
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
                        response_parts.append(types.Part.from_function_response(name=name, response=result))
                        if self.controller.stopped:
                            break
                    if finished or self.controller.stopped:
                        break
                llm_ms = (time.perf_counter() - step_t0) * 1000.0
                return model_parts, executed, response_parts, finished, settle_s, text_parts, config, llm_ms
            except Exception as exc:
                last_exc = exc
                low = str(exc).lower()
                # Do not retry if we already executed real desktop actions during this stream
                if executed == 0:
                    if "thinking" in low or "budget" in low or "level" in low:
                        if getattr(config, "thinking_config", None) is not None:
                            _NO_THINKING_LEVEL.add(self.model)
                            _NO_THINKING_BUDGET.add(self.model)
                            config = _build_speed_config(self.model, self.speed_profile, sys_prompt, tools)
                            continue
                    if "media_resolution" in low or "mediaresolution" in low:
                        if getattr(config, "media_resolution", None) is not None:
                            _NO_MEDIA_RES.add(self.model)
                            config = _build_speed_config(self.model, self.speed_profile, sys_prompt, tools)
                            continue
                    transient = any(tok in low for tok in ("429", "503", "500", "timeout", "temporar", "rate"))
                    if transient and attempt < 2:
                        self.emit(EngineEvent("status", f"Retrying API ({attempt + 2}/3)…"))
                        time.sleep(0.5 * (attempt + 1))
                        continue
                raise
        raise last_exc  # type: ignore[misc]


def _trim_old_images(contents: list[types.Content], keep_last_images: int = 2) -> None:
    image_locs: list[tuple[int, int]] = []
    for ci, content in enumerate(contents):
        for pi, part in enumerate(content.parts or []):
            inline = getattr(part, "inline_data", None)
            if inline and str(getattr(inline, "mime_type", "")).startswith("image/"):
                image_locs.append((ci, pi))
    to_drop = image_locs[:-keep_last_images] if len(image_locs) > keep_last_images else []
    for ci, pi in reversed(to_drop):
        contents[ci].parts[pi] = types.Part.from_text(text="[prev frame omitted]")


class LiveEngine:
    """Real-time Gemini Live API engine with smart frame-diff streaming & instant post-action updates."""

    def __init__(
        self,
        api_key: str,
        model: str,
        voice: str,
        capturer: ScreenCapturer,
        controller: PCController,
        emit: EventCallback,
        *,
        mode: str = "do",
        live_fps: float = 1.5,
        max_frame_width: int = 1024,
        jpeg_quality: int = 62,
        custom_instructions: str = "",
        client: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.voice = voice
        self.capturer = capturer
        self.controller = controller
        self.emit = emit
        self.mode = mode
        self.live_fps = max(0.3, min(4.0, float(live_fps)))
        self.max_frame_width = max_frame_width
        self.jpeg_quality = jpeg_quality
        self.custom_instructions = custom_instructions
        self._client = client

        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_async: asyncio.Event | None = None
        self._audio_queue: asyncio.Queue[bytes] | None = None
        self._text_queue: asyncio.Queue[str] | None = None
        self._running = False
        self._audio_io: LiveAudioIO | None = None
        self._last_thumb: Any = None
        self._last_sent_at: float = 0.0
        self._tool_busy: bool = False

    @property
    def running(self) -> bool:
        return self._running

    def set_muted(self, muted: bool) -> None:
        if self._audio_io:
            self._audio_io.set_muted(muted)

    def send_text(self, text: str) -> None:
        if not self._running or not self._loop or not self._text_queue:
            return
        self._loop.call_soon_threadsafe(self._text_queue.put_nowait, text)

    def start(self) -> None:
        if self._running:
            return
        self.controller.reset_run()
        self._running = True
        self.emit(EngineEvent("live_state", "connecting"))
        self.emit(EngineEvent("status", f"Connecting Live ({self.model})…"))
        self._thread = threading.Thread(target=self._thread_main, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.controller.request_stop()
        if self._audio_io:
            self._audio_io.clear_output()
        if self._loop and self._stop_async:
            self._loop.call_soon_threadsafe(self._stop_async.set)

    def _thread_main(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._session_main())
        except Exception as exc:
            msg = str(exc)
            if len(msg) > 280:
                msg = msg[:277] + "…"
            self.emit(
                EngineEvent(
                    "error",
                    f"Live session error: {msg}\nTip: Click Speak (or press Ctrl+Alt+V) for fast Voice Command mode on your Agent model.",
                )
            )
        finally:
            if self._audio_io:
                self._audio_io.stop()
                self._audio_io = None
            self._running = False
            self.emit(EngineEvent("live_state", "off"))
            self.emit(EngineEvent("status", "Ready"))
            try:
                self._loop.close()
            except Exception:
                pass
            self._loop = None

    def _on_mic_chunk(self, data: bytes) -> None:
        if self._loop and self._audio_queue and self._running:
            try:
                self._loop.call_soon_threadsafe(self._safe_enqueue_audio, data)
            except Exception:
                pass

    def _safe_enqueue_audio(self, data: bytes) -> None:
        assert self._audio_queue is not None
        if self._audio_queue.full():
            try:
                self._audio_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self._audio_queue.put_nowait(data)
        except asyncio.QueueFull:
            pass

    async def _session_main(self) -> None:
        self._stop_async = asyncio.Event()
        self._audio_queue = asyncio.Queue(maxsize=32)
        self._text_queue = asyncio.Queue()

        client = self._client or genai.Client(
            api_key=self.api_key,
            http_options={"api_version": "v1beta"},
        )
        config_kwargs: dict[str, Any] = {
            "response_modalities": [types.Modality.AUDIO],
            "speech_config": types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=self.voice)
                )
            ),
            "system_instruction": build_system_prompt(
                self.mode, live=True, custom_instructions=self.custom_instructions
            ),
            "tools": build_tools(self.mode, include_done=False),
            "input_audio_transcription": types.AudioTranscriptionConfig(),
            "output_audio_transcription": types.AudioTranscriptionConfig(),
            "context_window_compression": types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow()
            ),
        }
        if self.model not in _NO_LIVE_SPEED_EXTRAS:
            config_kwargs["media_resolution"] = types.MediaResolution.MEDIA_RESOLUTION_LOW
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
            config_kwargs["realtime_input_config"] = types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(
                    silence_duration_ms=450
                )
            )
        config = types.LiveConnectConfig(**config_kwargs)

        self._audio_io = LiveAudioIO(
            on_mic_chunk=self._on_mic_chunk,
            on_level=lambda lvl: self.emit(EngineEvent("mic_level", "", meta={"level": lvl})),
        )
        audio_ok, audio_msg = self._audio_io.start()
        if not audio_ok and audio_msg:
            self.emit(EngineEvent("status", audio_msg))

        try:
            async with client.aio.live.connect(model=self.model, config=config) as session:
                await self._run_live_tasks(session)
        except Exception as exc:
            low = str(exc).lower()
            if self.model not in _NO_LIVE_SPEED_EXTRAS and any(tok in low for tok in ("thinking", "media_resolution", "realtime_input", "invalid", "unsupported", "unknown")):
                _NO_LIVE_SPEED_EXTRAS.add(self.model)
                for k in ("media_resolution", "thinking_config", "realtime_input_config"):
                    config_kwargs.pop(k, None)
                config = types.LiveConnectConfig(**config_kwargs)
                async with client.aio.live.connect(model=self.model, config=config) as session:
                    await self._run_live_tasks(session)
            else:
                raise

    async def _run_live_tasks(self, session: Any) -> None:
        self.emit(EngineEvent("live_state", "live"))
        self.emit(EngineEvent("status", "Live • listening & watching screen"))

        tasks = [
            asyncio.create_task(self._pump_mic(session)),
            asyncio.create_task(self._pump_screen(session)),
            asyncio.create_task(self._pump_text(session)),
            asyncio.create_task(self._receive_loop(session)),
            asyncio.create_task(self._stop_async.wait()),
        ]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        for t in done:
            exc = t.exception() if not t.cancelled() else None
            if exc:
                raise exc

    async def _pump_mic(self, session: Any) -> None:
        assert self._audio_queue is not None
        while not self._stop_async.is_set():  # type: ignore[union-attr]
            chunk = await self._audio_queue.get()
            await session.send_realtime_input(
                audio=types.Blob(data=chunk, mime_type="audio/pcm;rate=16000")
            )

    async def _pump_screen(self, session: Any) -> None:
        interval = 1.0 / self.live_fps
        while not self._stop_async.is_set():  # type: ignore[union-attr]
            t0 = time.monotonic()
            if not self._tool_busy:
                try:
                    frame = await asyncio.to_thread(
                        self.capturer.capture,
                        self.max_frame_width,
                        self.jpeg_quality,
                        True,
                    )
                    now = time.monotonic()
                    if not frames_similar(self._last_thumb, frame.thumb) or (now - self._last_sent_at) >= 4.0:
                        self._last_thumb = frame.thumb
                        self._last_sent_at = now
                        await session.send_realtime_input(
                            video=types.Blob(data=frame.jpeg_bytes, mime_type="image/jpeg")
                        )
                except Exception:
                    pass
            spent = time.monotonic() - t0
            await asyncio.sleep(max(0.08, interval - spent))

    async def _pump_text(self, session: Any) -> None:
        assert self._text_queue is not None
        while not self._stop_async.is_set():  # type: ignore[union-attr]
            text = await self._text_queue.get()
            self.emit(EngineEvent("user", text))
            await session.send_client_content(
                turns=[types.Content(role="user", parts=[types.Part.from_text(text=text)])],
                turn_complete=True,
            )

    async def _receive_loop(self, session: Any) -> None:
        in_buf: list[str] = []
        out_buf: list[str] = []

        async for resp in session.receive():
            if self._stop_async.is_set():  # type: ignore[union-attr]
                break

            sc = getattr(resp, "server_content", None)
            if sc is not None:
                if getattr(sc, "interrupted", False):
                    if self._audio_io:
                        self._audio_io.clear_output()
                    out_buf.clear()

                it = getattr(sc, "input_transcription", None)
                if it and getattr(it, "text", None):
                    in_buf.append(it.text)

                ot = getattr(sc, "output_transcription", None)
                if ot and getattr(ot, "text", None):
                    out_buf.append(ot.text)

                model_turn = getattr(sc, "model_turn", None)
                if model_turn and getattr(model_turn, "parts", None):
                    for part in model_turn.parts:
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            if self._audio_io:
                                self._audio_io.play_pcm(inline.data)

                if getattr(sc, "turn_complete", False):
                    if in_buf:
                        self.emit(EngineEvent("user", "".join(in_buf).strip()))
                        in_buf.clear()
                    if out_buf:
                        self.emit(EngineEvent("assistant", "".join(out_buf).strip()))
                        out_buf.clear()

            tool_call = getattr(resp, "tool_call", None)
            if tool_call and getattr(tool_call, "function_calls", None):
                self._tool_busy = True
                try:
                    if in_buf:
                        self.emit(EngineEvent("user", "".join(in_buf).strip()))
                        in_buf.clear()
                    responses: list[types.FunctionResponse] = []
                    for fc in tool_call.function_calls:
                        name = getattr(fc, "name", "")
                        call_id = getattr(fc, "id", None)
                        args = dict(getattr(fc, "args", None) or {})
                        intent = str(args.pop("intent", "") or "").strip()
                        label = intent or _summarize_tool_call(name, args)
                        self.emit(EngineEvent("status", label))
                        act_t0 = time.perf_counter()
                        result = await asyncio.to_thread(self.controller.execute, name, args)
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
                                },
                            )
                        )
                        responses.append(types.FunctionResponse(id=call_id, name=name, response=result))
                    await session.send_tool_response(function_responses=responses)
                    self._last_thumb = None
                    try:
                        frame = await asyncio.to_thread(
                            self.capturer.capture, self.max_frame_width, self.jpeg_quality, True
                        )
                        self._last_thumb = frame.thumb
                        self._last_sent_at = time.monotonic()
                        await session.send_realtime_input(
                            video=types.Blob(data=frame.jpeg_bytes, mime_type="image/jpeg")
                        )
                    except Exception:
                        pass
                    self.emit(EngineEvent("status", "Live • listening & watching screen"))
                finally:
                    self._tool_busy = False


def _summarize_tool_call(name: str, args: dict[str, Any]) -> str:
    if name in {"click", "double_click", "right_click", "move_mouse"}:
        return f"{name.replace('_', ' ').title()} ({int(float(args.get('x', 0)))}, {int(float(args.get('y', 0)))})"
    if name == "type_text":
        txt = str(args.get("text", ""))
        return f"Type “{txt[:28]}{'…' if len(txt) > 28 else ''}”"
    if name == "hotkey":
        return f"Hotkey {'+'.join(str(k).upper() for k in (args.get('keys') or []))}"
    if name == "press_key":
        return f"Press {str(args.get('key', '')).upper()}"
    if name == "open_app":
        return f"Open {args.get('target', '')}"
    if name == "run_powershell":
        cmd = str(args.get("command", ""))
        return f"PowerShell: {cmd[:36]}{'…' if len(cmd) > 36 else ''}"
    if name in {"point_at", "highlight_region", "draw_arrow"}:
        lbl = str(args.get("label", "")).strip()
        return f"Highlight: {lbl}" if lbl else name.replace("_", " ").title()
    return name.replace("_", " ").title()
