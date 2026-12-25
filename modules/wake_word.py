"""Wake-Word Detection Engine ("Hey Patrik") with Honest Custom-Model Status & Working Local Activation."""
from __future__ import annotations

import io
import re
from contextlib import suppress
import threading
import time
import wave
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import numpy as np

from config import DATA_DIR, load_config, save_config
from core.logger import log_audit, logger
from core.state import emergency_stop, event_bus
from modules.voice import voice_engine

WAKE_MODELS_DIR = DATA_DIR / "wake_models"
WAKE_MODELS_DIR.mkdir(parents=True, exist_ok=True)
CUSTOM_WAKE_MODEL = WAKE_MODELS_DIR / "hey_patrik.onnx"


class WakeWordService:
    """
    Supports:
    1. Custom OpenWakeWord ONNX model if user provides hey_patrik.onnx in AppData\\Local\\PATRIK-AI\\wake_models.
    2. Temporary working local activation via energy-gated Faster-Whisper keyword spotting ("Hey Patrik" / "Patrik").
    3. Push-to-talk / dashboard button / hotkey triggers.
    Honestly reports whether a custom trained ONNX wake model is present.
    """

    def __init__(self) -> None:
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._on_wake_cb: Optional[Callable[[str], None]] = None
        self._last_trigger_ts = 0.0
        self._meter_ts = 0.0
        self._cancel = threading.Event()
        emergency_stop.register_callback(lambda _r: self.stop())

    def set_callback(self, cb: Callable[[str], None]) -> None:
        self._on_wake_cb = cb

    def status(self) -> Dict[str, Any]:
        cfg = load_config()
        custom_exists = CUSTOM_WAKE_MODEL.exists()
        return {
            "enabled": self._running,
            "configured_enabled": cfg.wake_word_enabled,
            "engine": cfg.wake_word_engine,
            "sensitivity": cfg.wake_word_sensitivity,
            "custom_onnx_present": custom_exists,
            "custom_onnx_path": str(CUSTOM_WAKE_MODEL),
            "active_mode": "openwakeword_custom" if (custom_exists and cfg.wake_word_engine == "openwakeword") else "whisper_keyword_spotter_fallback",
            "honest_note": (
                "Custom 'hey_patrik.onnx' model loaded."
                if custom_exists
                else "Custom OpenWakeWord 'hey_patrik.onnx' model is not trained yet. "
                     "Using energy-gated local Whisper keyword spotting ('Hey Patrik') + Push-to-Talk as working activation."
            ),
            "training_instructions": (
                "To train a dedicated ultra-low-CPU 'hey_patrik.onnx' model: "
                "1) Record 30+ clips of 'Hey Patrik' or generate synthetic samples using openWakeWord's training notebook; "
                f"2) Export the ONNX model and save it to {CUSTOM_WAKE_MODEL}; "
                "3) Switch wake_word_engine to 'openwakeword' in Settings."
            ),
        }

    def start(self) -> Dict[str, Any]:
        if emergency_stop.is_active():
            return {"ok": False, "error": "Emergency Stop is active."}
        if self._running:
            return {"ok": True, **self.status()}
        if self._thread and self._thread.is_alive():
            return {"ok": False, "error": "Previous listener is still closing"}
        self._cancel.clear()
        cfg = load_config()
        cfg.wake_word_enabled = True
        save_config(cfg)
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        log_audit("wake_word", "started", "ok", {"mode": self.status()["active_mode"]})
        event_bus.emit_sync("wake_word_state", self.status())
        return {"ok": True, **self.status()}

    def stop(self, persist: bool = True) -> Dict[str, Any]:
        self._running = False
        self._cancel.set()
        if persist:
            cfg = load_config()
            cfg.wake_word_enabled = False
            save_config(cfg)
        log_audit("wake_word", "stopped", "ok")
        event_bus.emit_sync("wake_word_state", self.status())
        return {"ok": True, **self.status()}

    def _meter(self, rms: float):
        now = time.monotonic()
        if now - self._meter_ts >= .1:
            self._meter_ts = now
            event_bus.emit_sync("mic_level", {"rms": round(rms, 1)})

    def _loop(self) -> None:
        delay = 1
        try:
            while self._running and not emergency_stop.is_active():
                start = time.monotonic()
                if CUSTOM_WAKE_MODEL.exists() and load_config().wake_word_engine == "openwakeword":
                    self._run_openwakeword_loop()
                if self._running and not emergency_stop.is_active():
                    self._run_whisper_keyword_loop()
                if self._cancel.wait(delay):
                    break
                delay = 1 if time.monotonic() - start > 60 else min(delay * 2, 30)
        finally:
            self._running = False

    def _run_openwakeword_loop(self) -> None:
        stream = pa = None
        try:
            import pyaudio
            from modules.audio_lifecycle import create_audio, release_audio
            from openwakeword.model import Model

            oww = Model(wakeword_models=[str(CUSTOM_WAKE_MODEL)], inference_framework="onnx")
            pa = create_audio(pyaudio)
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=16000,
                input=True,
                input_device_index=load_config().mic_device_index,
                frames_per_buffer=1280,
            )
            while self._running and not emergency_stop.is_active():
                cfg = load_config()
                if cfg.mic_muted or voice_engine.is_speaking():
                    if stream.is_active():
                        stream.stop_stream()
                    time.sleep(0.2)
                    continue
                if not stream.is_active():
                    stream.start_stream()
                audio = np.frombuffer(stream.read(1280, exception_on_overflow=False), dtype=np.int16)
                self._meter(float(np.sqrt(np.mean(audio.astype(np.float32) ** 2))))
                preds = oww.predict(audio)
                for _name, score in preds.items():
                    if float(score) >= 1.1 - cfg.wake_word_sensitivity and (time.monotonic() - self._last_trigger_ts) > 4.0:
                        self._last_trigger_ts = time.monotonic()
                        self._handle_wake("")
        except Exception as exc:
            logger.warning("OpenWakeWord loop fell back to whisper keyword spotter: %s", exc)
        finally:
            if stream is not None:
                with suppress(Exception):
                    stream.close()
            if pa is not None:
                with suppress(Exception):
                    release_audio(pa)

    def _run_whisper_keyword_loop(self) -> None:
        stream = pa = None
        try:
            import pyaudio
            from modules.audio_lifecycle import create_audio, release_audio
            pa = create_audio(pyaudio)
            rate = 16000
            chunk = 1024
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=rate,
                input=True,
                input_device_index=load_config().mic_device_index,
                frames_per_buffer=chunk,
            )
            ring = []
            max_frames = int((rate / chunk) * 2.2)
            while self._running and not emergency_stop.is_active():
                cfg = load_config()
                if cfg.mic_muted or voice_engine.is_speaking():
                    if stream.is_active():
                        stream.stop_stream()
                    ring.clear()
                    time.sleep(0.25)
                    continue
                if not stream.is_active():
                    stream.start_stream()
                data = stream.read(chunk, exception_on_overflow=False)
                ring.append(data)
                if len(ring) > max_frames:
                    ring.pop(0)
                rms = float(np.sqrt(np.mean(np.frombuffer(data, dtype=np.int16).astype(np.float32) ** 2)))
                self._meter(rms)
                if rms > (1100 - 1000 * cfg.wake_word_sensitivity) and len(ring) >= int((rate / chunk) * 1.2) and (time.monotonic() - self._last_trigger_ts) > 5.0:
                    buf = io.BytesIO()
                    with wave.open(buf, "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(rate)
                        wf.writeframes(b"".join(ring))
                    ring.clear()
                    res = voice_engine.transcribe_bytes(buf.getvalue(), language="en")
                    txt = (res.get("text") or "").lower()
                    match = re.match(r"^\s*(?:hey[, ]+)?patri(?:ck|k)\b", txt)
                    if match:
                        self._last_trigger_ts = time.monotonic()
                        cleaned = txt[match.end():].strip(" ,.!?")
                        self._handle_wake(cleaned)
        except Exception as exc:
            logger.warning("Wake-word listener stopped: %s", exc)
        finally:
            if stream is not None:
                with suppress(Exception):
                    stream.close()
            if pa is not None:
                with suppress(Exception):
                    release_audio(pa)

    def _handle_wake(self, inline_command: str) -> None:
        if self._cancel.is_set() or emergency_stop.is_active() or load_config().mic_muted:
            return
        event_bus.emit_sync("wake_word_triggered", {"has_command": bool(inline_command)})
        log_audit("wake_word", "triggered", "ok", {"has_command": bool(inline_command)})
        if inline_command and len(inline_command) > 3:
            if self._on_wake_cb:
                self._on_wake_cb(inline_command)
            return
        voice_engine.speak("Yes, I am listening.")
        time.sleep(1.2)
        heard = voice_engine.listen_once()
        cmd = (heard.get("text") or "").strip()
        if cmd and self._on_wake_cb and not self._cancel.is_set() and not emergency_stop.is_active() and not load_config().mic_muted:
            self._on_wake_cb(cmd)


wake_word_service = WakeWordService()
