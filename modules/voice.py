"""Complete Offline Voice Engine: Faster-Whisper STT (EN/ML) + Windows TTS with Echo Guard."""
from __future__ import annotations

import io
import queue
from contextlib import suppress
import threading
import time
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np

from config import DATA_DIR, load_config, save_config
from core.logger import log_audit, logger
from core.state import emergency_stop, event_bus


class VoiceEngine:
    def __init__(self) -> None:
        self._whisper_model = None
        self._whisper_model_name = ""
        self._whisper_lock = threading.Lock()

        self._tts_queue: queue.Queue[Optional[str]] = queue.Queue()
        self._tts_stop_event = threading.Event()
        self._is_speaking = False
        self._last_spoke_ended = 0.0
        self._is_listening = False
        self._tts_thread = threading.Thread(target=self._tts_worker, daemon=True)
        self._tts_thread.start()

        emergency_stop.register_callback(lambda _r: self.stop_all())

    def stop_all(self) -> None:
        self.stop_speaking()
        self._is_listening = False

    def is_speaking(self) -> bool:
        return self._is_speaking or (time.monotonic() - self._last_spoke_ended) < 0.7

    # --- TTS (Windows SAPI via pyttsx3) ---
    def list_tts_voices(self) -> List[Dict[str, str]]:
        try:
            import comtypes
            import pyttsx3
            comtypes.CoInitialize()
            eng = pyttsx3.init()
            voices = [{"id": v.id, "name": v.name} for v in eng.getProperty("voices")]
            eng.stop()
            return voices
        except Exception as exc:
            return [{"id": "", "name": f"Unavailable: {exc}"}]

    def speak(self, text: str) -> Dict[str, Any]:
        if emergency_stop.is_active():
            return {"ok": False, "skipped": True, "error": "Emergency Stop is active. Voice output is disabled."}
        if not text.strip():
            return {"ok": False, "skipped": True, "error": "Enter text before requesting voice output."}
        self._tts_stop_event.clear()
        self._tts_queue.put(text.strip())
        return {"ok": True, "queued": True}

    def stop_speaking(self) -> None:
        self._tts_stop_event.set()
        while not self._tts_queue.empty():
            try:
                self._tts_queue.get_nowait()
            except Exception:
                break
        self._is_speaking = False
        event_bus.emit_sync("voice_state", {"speaking": False, "listening": self._is_listening})

    def _tts_worker(self) -> None:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:
            pass
        while True:
            text = self._tts_queue.get()
            if text is None:
                break
            if self._tts_stop_event.is_set() or emergency_stop.is_active():
                continue
            try:
                import pyttsx3
                cfg = load_config()
                eng = pyttsx3.init()
                eng.setProperty("rate", int(cfg.tts_rate))
                if cfg.tts_voice:
                    eng.setProperty("voice", cfg.tts_voice)
                self._is_speaking = True
                event_bus.emit_sync("voice_state", {"speaking": True, "listening": self._is_listening, "text": text[:140]})
                eng.say(text)
                eng.runAndWait()
                eng.stop()
            except Exception as exc:
                logger.warning("TTS error: %s", exc)
            finally:
                self._is_speaking = False
                self._last_spoke_ended = time.monotonic()
                event_bus.emit_sync("voice_state", {"speaking": False, "listening": self._is_listening})

    # --- Audio Input Devices ---
    @staticmethod
    def list_microphones() -> List[Dict[str, Any]]:
        try:
            import pyaudio
            from modules.audio_lifecycle import create_audio, release_audio
            pa = create_audio(pyaudio)
            try:
                devs = []
                for idx in range(pa.get_device_count()):
                    info = pa.get_device_info_by_index(idx)
                    if int(info.get("maxInputChannels", 0)) > 0:
                        devs.append({
                            "index": idx,
                            "name": info.get("name"),
                            "sample_rate": int(info.get("defaultSampleRate", 16000)),
                        })
            finally:
                release_audio(pa)
            return devs
        except Exception as exc:
            return [{"index": -1, "name": f"Audio error: {exc}"}]

    # --- Whisper STT ---
    def _get_whisper(self):
        cfg = load_config()
        model_name = cfg.whisper_model or "tiny"
        with self._whisper_lock:
            if self._whisper_model is None or self._whisper_model_name != model_name:
                from faster_whisper import WhisperModel
                self._whisper_model = WhisperModel(model_name, device="cpu", compute_type="int8", cpu_threads=3)
                self._whisper_model_name = model_name
            return self._whisper_model

    def transcribe_bytes(self, wav_bytes: bytes, language: Optional[str] = None) -> Dict[str, Any]:
        cfg = load_config()
        lang = language or cfg.voice_language
        lang_arg = None if lang in ("", "auto") else lang

        try:
            # Decode in memory. PyAV 19 removed the metadata_errors argument
            # used by the installed Whisper file decoder.
            import av
            chunks = []
            with av.open(io.BytesIO(wav_bytes), mode="r") as source:
                convert = av.AudioResampler(format="fltp", layout="mono", rate=16000)
                for frame in source.decode(audio=0):
                    frame.pts = None
                    chunks.extend(part.to_ndarray().reshape(-1) for part in convert.resample(frame))
                chunks.extend(part.to_ndarray().reshape(-1) for part in convert.resample(None))
            if not chunks:
                return {"ok": False, "error": "No audio captured.", "text": ""}
            samples = np.concatenate(chunks).astype(np.float32, copy=False)
            model = self._get_whisper()
            segments, info = model.transcribe(samples, language=lang_arg, vad_filter=True)
            text = " ".join(seg.text.strip() for seg in segments).strip()
            return {
                "ok": True,
                "text": text,
                "language": info.language,
                "language_probability": round(float(info.language_probability), 3),
                "model": self._whisper_model_name,
            }
        except Exception as exc:
            logger.warning("Transcription failed: %s", exc)
            return {"ok": False, "error": str(exc), "text": ""}

    def listen_once(self, timeout_sec: Optional[float] = None, language: Optional[str] = None) -> Dict[str, Any]:
        cfg = load_config()
        if emergency_stop.is_active():
            return {"ok": False, "error": "Emergency Stop is active."}
        if cfg.mic_muted:
            return {"ok": False, "error": "Microphone is muted."}
        if self.is_speaking():
            return {"ok": False, "error": "Assistant is currently speaking (echo prevention)."}

        duration = min(20.0, max(2.0, float(timeout_sec or cfg.listening_timeout_sec)))
        rate = 16000
        chunk = 1024

        try:
            import pyaudio
            from modules.audio_lifecycle import create_audio, release_audio
            pa = create_audio(pyaudio)
            stream = None
            try:
                stream = pa.open(
                    format=pyaudio.paInt16,
                    channels=1,
                    rate=rate,
                    input=True,
                    input_device_index=cfg.mic_device_index,
                    frames_per_buffer=chunk,
                )
                self._is_listening = True
                event_bus.emit_sync("voice_state", {"listening": True, "speaking": False})

                frames: List[bytes] = []
                silent_chunks = 0
                heard_speech = False
                max_chunks = int((rate / chunk) * duration)
                silence_limit = int((rate / chunk) * 1.4)

                for _ in range(max_chunks):
                    if emergency_stop.is_active() or load_config().mic_muted or self.is_speaking():
                        break
                    data = stream.read(chunk, exception_on_overflow=False)
                    frames.append(data)
                    samples = np.frombuffer(data, dtype=np.int16)
                    rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
                    if rms > 350:
                        heard_speech = True
                        silent_chunks = 0
                    elif heard_speech:
                        silent_chunks += 1
                        if silent_chunks > silence_limit:
                            break

            finally:
                if stream is not None:
                    with suppress(Exception):
                        stream.stop_stream()
                    with suppress(Exception):
                        stream.close()
                release_audio(pa)
        except Exception as exc:
            self._is_listening = False
            event_bus.emit_sync("voice_state", {"listening": False, "speaking": False})
            return {"ok": False, "error": f"Microphone capture error: {exc}"}

        self._is_listening = False
        event_bus.emit_sync("voice_state", {"listening": False, "speaking": False})

        if not frames:
            return {"ok": False, "error": "No audio captured."}

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(b"".join(frames))

        res = self.transcribe_bytes(buf.getvalue(), language=language)
        log_audit("voice", "listen_once", "ok" if res.get("ok") else "failed", {"has_text": bool(res.get("text"))})
        return res

    def status(self) -> Dict[str, Any]:
        cfg = load_config()
        return {
            "listening": self._is_listening,
            "speaking": self._is_speaking,
            "mic_muted": cfg.mic_muted,
            "mic_device_index": cfg.mic_device_index,
            "whisper_model": cfg.whisper_model,
            "whisper_loaded": self._whisper_model is not None,
            "language": cfg.voice_language,
            "tts_rate": cfg.tts_rate,
            "tts_voice": cfg.tts_voice,
            "save_voice_recordings": False,
        }

    @staticmethod
    def set_mute(muted: bool) -> Dict[str, Any]:
        cfg = load_config()
        cfg.mic_muted = muted
        save_config(cfg)
        return {"ok": True, "mic_muted": cfg.mic_muted}


voice_engine = VoiceEngine()
