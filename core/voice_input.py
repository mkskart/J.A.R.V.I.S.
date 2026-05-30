"""Voice input: openWakeWord wake word + Whisper STT.

Two modes share one VoiceInput instance:

* `wait_for_wake_word()` — passive listener. Streams 16 kHz frames from
  PyAudio into openWakeWord until the configured wake word ("hey_jarvis"
  by default) is detected, then returns control to active listening.
* `record_until_silence()` + `transcribe()` — active mode. Records until
  the user stops speaking, hands the buffer to Whisper, returns the
  transcript.

Both gracefully degrade: missing mic, missing openWakeWord install, or
missing Whisper model produce log warnings and falsy returns rather than
crashes. openWakeWord is fully offline and needs no API key.
"""

from __future__ import annotations

import asyncio
import logging
import wave
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Optional

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_DURATION_MS = 30
FRAME_LEN = int(SAMPLE_RATE * FRAME_DURATION_MS / 1000)

# openWakeWord expects 80 ms chunks at 16 kHz (1280 samples).
OWW_FRAME_LEN = 1280
OWW_THRESHOLD = 0.5

# Built-in openWakeWord models that ship with the package.
_OWW_BUILTIN = {"hey_jarvis", "alexa", "hey_mycroft", "hey_rhasspy", "timer", "weather"}


class VoiceInput:
    """Wake-word + speech-to-text. All blocking work is run in threads."""

    def __init__(
        self,
        whisper_model: str = "base",
        wake_keyword: str = "hey_jarvis",
        mic_index: Optional[int] = None,
        silence_threshold_ms: int = 800,
        energy_threshold: int = 300,
        max_listen_seconds: int = 10,
    ):
        self.whisper_model_name = whisper_model
        self.wake_keyword = self._resolve_wake_keyword(wake_keyword)
        self.mic_index = mic_index
        self.silence_threshold_ms = silence_threshold_ms
        self.energy_threshold = energy_threshold
        self.max_listen_seconds = max_listen_seconds

        self._whisper = None
        self._oww = None
        self._pyaudio = None
        self._stop_flag = False

    @staticmethod
    def _resolve_wake_keyword(requested: str) -> str:
        """Map common aliases (e.g. 'jarvis') to openWakeWord's model names."""
        key = (requested or "").strip().lower().replace(" ", "_")
        if key in _OWW_BUILTIN:
            return key
        if key in {"jarvis", "hey jarvis", "heyjarvis"}:
            return "hey_jarvis"
        if key in {"mycroft", "hey mycroft"}:
            return "hey_mycroft"
        # Fall back to hey_jarvis — the user can override via config.
        return "hey_jarvis"

    # ------------------------------------------------------------------
    # Lazy initializers — keep startup snappy and tolerate missing deps.
    # ------------------------------------------------------------------
    def _load_whisper(self):
        if self._whisper is not None:
            return self._whisper
        try:
            import whisper  # type: ignore

            log.info("Loading Whisper '%s' model...", self.whisper_model_name)
            self._whisper = whisper.load_model(self.whisper_model_name)
            log.info("Whisper loaded.")
        except Exception as exc:
            log.error("Failed to load Whisper: %s", exc)
            self._whisper = None
        return self._whisper

    def _load_pyaudio(self):
        if self._pyaudio is not None:
            return self._pyaudio
        try:
            import pyaudio  # type: ignore

            self._pyaudio = pyaudio.PyAudio()
        except Exception as exc:
            log.error("PyAudio init failed (mic unavailable?): %s", exc)
            self._pyaudio = None
        return self._pyaudio

    def _load_oww(self):
        if self._oww is not None:
            return self._oww
        try:
            from openwakeword.model import Model  # type: ignore
            from openwakeword.utils import download_models  # type: ignore

            # First-run downloads the small pre-trained models into the
            # openwakeword package dir. No-op on subsequent calls.
            try:
                download_models()
            except Exception as exc:
                log.debug("openWakeWord download_models skipped: %s", exc)

            log.info("openWakeWord wake-word: '%s'", self.wake_keyword)
            self._oww = Model(
                wakeword_models=[self.wake_keyword],
                inference_framework="onnx",
            )
        except ImportError:
            log.warning(
                "openwakeword not installed; wake-word disabled. "
                "Install with: pip install openwakeword"
            )
            self._oww = None
        except Exception as exc:
            log.error("openWakeWord init failed: %s", exc)
            self._oww = None
        return self._oww

    # ------------------------------------------------------------------
    # Chime — generated in-memory so no audio assets are needed.
    # ------------------------------------------------------------------
    def play_chime(self) -> None:
        """Play a short two-tone beep on the default output device."""
        try:
            import sounddevice as sd

            t = np.linspace(0, 0.18, int(44100 * 0.18), False)
            tone1 = 0.25 * np.sin(880 * 2 * np.pi * t)
            tone2 = 0.25 * np.sin(1320 * 2 * np.pi * t)
            wave_arr = np.concatenate([tone1, tone2]).astype(np.float32)
            sd.play(wave_arr, samplerate=44100, blocking=True)
        except Exception as exc:
            log.debug("Chime suppressed: %s", exc)

    # ------------------------------------------------------------------
    # Wake-word loop
    # ------------------------------------------------------------------
    async def wait_for_wake_word(self) -> bool:
        """Block until the wake word is heard; return True on success, False on shutdown.

        Internally runs the blocking openWakeWord read loop in a worker thread.
        """
        return await asyncio.to_thread(self._wake_word_blocking)

    def _wake_word_blocking(self) -> bool:
        import pyaudio  # type: ignore

        oww = self._load_oww()
        pa = self._load_pyaudio()
        if oww is None or pa is None:
            # Wake word unavailable: pretend it triggered immediately after a long wait
            # so the rest of the loop still ticks. Caller can fall back to text mode.
            import time
            time.sleep(2.0)
            return False

        try:
            stream = pa.open(
                rate=SAMPLE_RATE,
                channels=1,
                format=pyaudio.paInt16,
                input=True,
                input_device_index=self.mic_index,
                frames_per_buffer=OWW_FRAME_LEN,
            )
        except Exception as exc:
            log.error("Failed to open mic for wake word: %s", exc)
            return False

        log.info("Wake-word listening (openWakeWord)...")
        try:
            while not self._stop_flag:
                pcm = stream.read(OWW_FRAME_LEN, exception_on_overflow=False)
                samples = np.frombuffer(pcm, dtype=np.int16)
                scores = oww.predict(samples)
                # scores is {model_name: float in [0,1]}
                if any(score >= OWW_THRESHOLD for score in scores.values()):
                    log.info("Wake word detected (scores=%s).", scores)
                    # Reset internal buffers so the next call starts clean.
                    try:
                        oww.reset()
                    except Exception:
                        pass
                    return True
        finally:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
        return False

    # ------------------------------------------------------------------
    # Active listening (record until silence)
    # ------------------------------------------------------------------
    async def record_until_silence(self) -> Optional[bytes]:
        """Record raw PCM until the user stops speaking. Returns WAV-encoded bytes."""
        return await asyncio.to_thread(self._record_blocking)

    def _record_blocking(self) -> Optional[bytes]:
        import pyaudio  # type: ignore

        pa = self._load_pyaudio()
        if pa is None:
            return None

        try:
            stream = pa.open(
                rate=SAMPLE_RATE,
                channels=1,
                format=pyaudio.paInt16,
                input=True,
                input_device_index=self.mic_index,
                frames_per_buffer=FRAME_LEN,
            )
        except Exception as exc:
            log.error("Mic open failed: %s", exc)
            return None

        frames: list[bytes] = []
        silent_ms = 0
        spoke = False
        elapsed_ms = 0
        try:
            while True:
                buf = stream.read(FRAME_LEN, exception_on_overflow=False)
                frames.append(buf)
                # RMS energy in this frame.
                samples = np.frombuffer(buf, dtype=np.int16).astype(np.float32)
                energy = float(np.sqrt(np.mean(samples ** 2))) if samples.size else 0.0
                if energy > self.energy_threshold:
                    spoke = True
                    silent_ms = 0
                else:
                    if spoke:
                        silent_ms += FRAME_DURATION_MS
                elapsed_ms += FRAME_DURATION_MS
                if spoke and silent_ms >= self.silence_threshold_ms:
                    break
                if elapsed_ms >= self.max_listen_seconds * 1000:
                    break
        finally:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass

        if not spoke:
            return None

        # Encode as WAV in-memory so Whisper can read it.
        tmp = NamedTemporaryFile(suffix=".wav", delete=False)
        try:
            with wave.open(tmp.name, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(b"".join(frames))
            return tmp.name.encode("utf-8")
        finally:
            tmp.close()

    async def transcribe(self, wav_path_or_bytes: bytes | str) -> Optional[str]:
        """Run Whisper on a WAV file path (returned by record_until_silence)."""
        return await asyncio.to_thread(self._transcribe_blocking, wav_path_or_bytes)

    def _transcribe_blocking(self, wav_path_or_bytes: bytes | str) -> Optional[str]:
        model = self._load_whisper()
        if model is None:
            return None
        path = (
            wav_path_or_bytes.decode("utf-8")
            if isinstance(wav_path_or_bytes, bytes)
            else wav_path_or_bytes
        )
        try:
            result = model.transcribe(path, fp16=False, language="en")
            text = (result.get("text") or "").strip()
            return text or None
        except Exception as exc:
            log.error("Whisper transcription failed: %s", exc)
            return None
        finally:
            try:
                Path(path).unlink(missing_ok=True)
            except Exception:
                pass

    async def transcribe_file(self, path: str) -> Optional[str]:
        """Public helper: transcribe an existing audio file (for testing)."""
        return await self.transcribe(path)

    # ------------------------------------------------------------------
    def stop(self) -> None:
        """Signal the wake-word loop to exit at the next frame boundary."""
        self._stop_flag = True

    def close(self) -> None:
        """Release openWakeWord and PyAudio handles."""
        # openWakeWord has no explicit close; drop the reference.
        self._oww = None
        try:
            if self._pyaudio is not None:
                self._pyaudio.terminate()
        except Exception:
            pass
