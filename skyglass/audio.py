"""Real-time audio I/O for Live API, push-to-talk Voice Commands, and instant local TTS."""
from __future__ import annotations

import asyncio
import collections
import io
import os
import re
import threading
import time
import wave
from typing import Callable

import numpy as np

try:
    import sounddevice as sd
except Exception:
    sd = None  # type: ignore[assignment]

try:
    import edge_tts
except Exception:
    edge_tts = None  # type: ignore[assignment]

try:
    import soundfile as sf
except Exception:
    sf = None  # type: ignore[assignment]


INPUT_RATE = 16000
OUTPUT_RATE = 24000
INPUT_BLOCK = 1024  # ~64ms chunks


def audio_available() -> bool:
    if sd is None:
        return False
    try:
        devs = sd.query_devices()
        has_in = any(d.get("max_input_channels", 0) > 0 for d in devs)
        has_out = any(d.get("max_output_channels", 0) > 0 for d in devs)
        return has_in and has_out
    except Exception:
        return False


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = INPUT_RATE) -> bytes:
    """Wrap raw 16-bit mono PCM bytes into an in-memory WAV buffer."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class VoiceCommandRecorder:
    """Records a spoken command with live level meter and automatic silence detection."""

    def __init__(
        self,
        on_complete: Callable[[bytes], None],
        on_level: Callable[[float], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        *,
        silence_threshold: float = 0.018,
        silence_duration_s: float = 1.25,
        max_duration_s: float = 18.0,
    ) -> None:
        self._on_complete = on_complete
        self._on_level = on_level
        self._on_error = on_error
        self._silence_threshold = silence_threshold
        self._silence_duration_s = silence_duration_s
        self._max_duration_s = max_duration_s

        self._lock = threading.Lock()
        self._chunks: list[bytes] = []
        self._running = False
        self._stream = None
        self._started_at = 0.0
        self._heard_speech = False
        self._last_voice_at = 0.0
        self._finished = False

    @property
    def recording(self) -> bool:
        return self._running

    def start(self) -> tuple[bool, str]:
        if sd is None:
            return False, "sounddevice is not installed"
        if self._running:
            return True, ""
        with self._lock:
            self._chunks.clear()
            self._heard_speech = False
            self._finished = False
            self._started_at = time.monotonic()
            self._last_voice_at = self._started_at
        try:
            self._stream = sd.RawInputStream(
                samplerate=INPUT_RATE,
                channels=1,
                dtype="int16",
                blocksize=INPUT_BLOCK,
                callback=self._callback,
            )
            self._stream.start()
            self._running = True
            return True, ""
        except Exception as exc:
            self._running = False
            msg = f"Microphone failed: {exc}"
            if self._on_error:
                self._on_error(msg)
            return False, msg

    def stop(self, submit: bool = True) -> None:
        with self._lock:
            if self._finished:
                return
            self._finished = True
            self._running = False
            stream = self._stream
            self._stream = None
            raw = b"".join(self._chunks)
            self._chunks.clear()
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if self._on_level:
            self._on_level(0.0)
        if submit and len(raw) >= INPUT_RATE * 2 // 5:  # >= 0.2s of audio
            wav_bytes = pcm16_to_wav_bytes(raw, INPUT_RATE)
            self._on_complete(wav_bytes)
        elif submit and self._on_error:
            self._on_error("Didn't catch any speech — try again.")

    def _callback(self, indata, frames, time_info, status) -> None:
        if not self._running:
            return
        data = bytes(indata)
        arr = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
        if self._on_level:
            self._on_level(min(1.0, rms * 5.0))

        now = time.monotonic()
        auto_stop = False
        with self._lock:
            if self._finished:
                return
            self._chunks.append(data)
            if rms >= self._silence_threshold:
                self._heard_speech = True
                self._last_voice_at = now
            if self._heard_speech and (now - self._last_voice_at) >= self._silence_duration_s:
                auto_stop = True
            elif (now - self._started_at) >= self._max_duration_s:
                auto_stop = True

        if auto_stop:
            # Close stream off the PortAudio callback thread to avoid deadlock
            threading.Thread(target=self.stop, kwargs={"submit": True}, daemon=True).start()


def clean_text_for_speech(text: str) -> str:
    """Strip markdown, code ticks, URLs, and symbols so speech sounds naturally spoken."""
    s = (text or "").strip()
    if not s:
        return ""
    s = re.sub(r"https?://\S+", "the link", s)
    s = re.sub(r"```[\s\S]*?```", " ", s)
    s = re.sub(r"[`*_~#>]+", "", s)
    s = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > 280:
        s = s[:277].rsplit(" ", 1)[0] + "."
    return s


class SpeakerTTS:
    """Natural human neural TTS (edge-tts -> soundfile -> sounddevice) with instant cancel & offline SAPI fallback."""

    def __init__(self, voice: str = "en-US-AriaNeural", rate: str = "+8%") -> None:
        self.voice = voice
        self.rate = rate
        self._lock = threading.Lock()
        self._gen = 0
        self._active_sapi: object | None = None
        self._out_stream = None

    def set_voice(self, voice: str, rate: str | None = None) -> None:
        if voice:
            self.voice = voice
        if rate is not None:
            self.rate = rate

    def speak(self, text: str, voice_override: str | None = None) -> None:
        clean = clean_text_for_speech(text)
        if not clean:
            return
        gen = self._bump_and_stop()
        chosen_voice = voice_override or self.voice

        def _worker() -> None:
            if edge_tts is not None and sf is not None and sd is not None:
                ok = self._speak_neural(clean, chosen_voice, gen)
                if ok:
                    return
            # Check cancellation before falling back offline
            with self._lock:
                if gen != self._gen:
                    return
            self._speak_sapi(clean, gen)

        threading.Thread(target=_worker, daemon=True).start()

    def preview(self, voice: str) -> None:
        self.speak("Hi, I'm Skyglass. Ready whenever you are.", voice_override=voice)

    def _speak_neural(self, text: str, voice: str, gen: int) -> bool:
        try:
            async def _fetch() -> bytes:
                comm = edge_tts.Communicate(text, voice=voice, rate=self.rate)
                buf = bytearray()
                async for chunk in comm.stream():
                    with self._lock:
                        if gen != self._gen:
                            return b""
                    if chunk["type"] == "audio":
                        buf.extend(chunk["data"])
                return bytes(buf)

            mp3_bytes = asyncio.run(_fetch())
            if not mp3_bytes:
                return True  # cancelled cleanly — do not trigger robotic fallback
            with self._lock:
                if gen != self._gen:
                    return True

            pcm, sr = sf.read(io.BytesIO(mp3_bytes), dtype="int16", always_2d=False)
            if pcm.ndim > 1:
                pcm = pcm[:, 0]
            pcm_bytes = np.ascontiguousarray(pcm, dtype=np.int16).tobytes()

            offset = 0
            chunk_bytes = 4096  # ~85 ms blocks at 24 kHz mono int16 for crisp instant cancel
            stream = sd.RawOutputStream(samplerate=int(sr), channels=1, dtype="int16", blocksize=2048)
            with self._lock:
                if gen != self._gen:
                    return True
                self._out_stream = stream
            stream.start()
            try:
                while offset < len(pcm_bytes):
                    with self._lock:
                        if gen != self._gen:
                            break
                    end = min(len(pcm_bytes), offset + chunk_bytes)
                    stream.write(pcm_bytes[offset:end])
                    offset = end
            finally:
                with self._lock:
                    if self._out_stream is stream:
                        self._out_stream = None
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            return True
        except Exception:
            return False

    def _speak_sapi(self, clean: str, gen: int) -> None:
        if os.name != "nt":
            return
        try:
            import pythoncom  # type: ignore[import-untyped]
            import win32com.client  # type: ignore[import-untyped]

            pythoncom.CoInitialize()
            try:
                with self._lock:
                    if gen != self._gen:
                        return
                voice = win32com.client.Dispatch("SAPI.SpVoice")
                voice.Rate = 2
                with self._lock:
                    if gen != self._gen:
                        return
                    self._active_sapi = voice
                voice.Speak(clean, 0)
            finally:
                with self._lock:
                    self._active_sapi = None
                pythoncom.CoUninitialize()
        except Exception:
            pass

    def _bump_and_stop(self) -> int:
        with self._lock:
            self._gen += 1
            gen = self._gen
            sapi = self._active_sapi
            stream = self._out_stream
            self._out_stream = None
        if sapi is not None:
            try:
                sapi.Speak("", 2 | 1)  # type: ignore[attr-defined]
            except Exception:
                pass
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass
        return gen

    def stop(self) -> None:
        self._bump_and_stop()


class LiveAudioIO:
    """Low-latency bidirectional PCM audio bridge with instant barge-in flush."""

    def __init__(
        self,
        on_mic_chunk: Callable[[bytes], None],
        on_level: Callable[[float], None] | None = None,
    ) -> None:
        self._on_mic_chunk = on_mic_chunk
        self._on_level = on_level
        self._muted = False
        self._running = False
        self._in_stream = None
        self._out_stream = None
        self._out_lock = threading.Lock()
        self._out_chunks: collections.deque[bytes] = collections.deque()
        self._out_rem = b""

    @property
    def muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        if muted and self._on_level:
            self._on_level(0.0)

    def start(self) -> tuple[bool, str]:
        if sd is None:
            return False, "sounddevice is not installed"
        if self._running:
            return True, ""
        try:
            self._out_stream = sd.RawOutputStream(
                samplerate=OUTPUT_RATE,
                channels=1,
                dtype="int16",
                blocksize=1200,
                callback=self._output_callback,
            )
            self._out_stream.start()
        except Exception as exc:
            self.stop()
            return False, f"Speaker init failed: {exc}"

        try:
            self._in_stream = sd.RawInputStream(
                samplerate=INPUT_RATE,
                channels=1,
                dtype="int16",
                blocksize=INPUT_BLOCK,
                callback=self._input_callback,
            )
            self._in_stream.start()
        except Exception as exc:
            self._running = True
            return False, f"Microphone init failed: {exc}"

        self._running = True
        return True, ""

    def stop(self) -> None:
        self._running = False
        self.clear_output()
        for attr in ("_in_stream", "_out_stream"):
            stream = getattr(self, attr)
            setattr(self, attr, None)
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
        if self._on_level:
            self._on_level(0.0)

    def play_pcm(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes or not self._running:
            return
        with self._out_lock:
            self._out_chunks.append(pcm_bytes)

    def clear_output(self) -> None:
        with self._out_lock:
            self._out_chunks.clear()
            self._out_rem = b""

    def is_speaking(self) -> bool:
        with self._out_lock:
            return bool(self._out_chunks or self._out_rem)

    def _input_callback(self, indata, frames, time_info, status) -> None:
        if not self._running:
            return
        data = bytes(indata)
        if self._muted:
            if self._on_level:
                self._on_level(0.0)
            return
        if self._on_level:
            arr = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
            self._on_level(min(1.0, rms * 4.5))
        try:
            self._on_mic_chunk(data)
        except Exception:
            pass

    def _output_callback(self, outdata, frames, time_info, status) -> None:
        needed = frames * 2
        buf = bytearray()
        with self._out_lock:
            if self._out_rem:
                take = min(needed, len(self._out_rem))
                buf.extend(self._out_rem[:take])
                self._out_rem = self._out_rem[take:]
            while len(buf) < needed and self._out_chunks:
                chunk = self._out_chunks.popleft()
                take = min(needed - len(buf), len(chunk))
                buf.extend(chunk[:take])
                if take < len(chunk):
                    self._out_rem = chunk[take:]
        if len(buf) < needed:
            buf.extend(b"\x00" * (needed - len(buf)))
        outdata[:] = bytes(buf)
