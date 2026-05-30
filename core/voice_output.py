"""Text-to-speech via pyttsx3 (Windows SAPI).

pyttsx3's run loop is finicky from background threads on Windows: every speech
call must own its driver instance for the duration of the utterance. We use a
single worker thread fed by an asyncio.Queue so callers can `await speak()`
without blocking the event loop.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import re
import threading
from typing import AsyncIterator, Optional

log = logging.getLogger(__name__)

SENTENCE_END_RE = re.compile(r"(?<=[\.\!\?])\s+")


class VoiceOutput:
    """Threaded pyttsx3 wrapper with streaming sentence support."""

    def __init__(self, rate: int = 175, volume: float = 0.9):
        self.rate = rate
        self.volume = volume
        self._q: "queue.Queue[Optional[str]]" = queue.Queue()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._voice_name: str = "(none)"
        self._available: bool = self._probe()
        if self._available:
            self._thread = threading.Thread(target=self._worker, daemon=True)
            self._thread.start()

    # ------------------------------------------------------------------
    def _probe(self) -> bool:
        """Initialize pyttsx3 once to pick a voice and confirm the engine works."""
        try:
            import pyttsx3  # type: ignore

            engine = pyttsx3.init()
            preferred_terms = ("david", "zira", "english")
            chosen = None
            for v in engine.getProperty("voices"):
                vid_l = (v.id or "").lower() + " " + (v.name or "").lower()
                if any(p in vid_l for p in preferred_terms):
                    chosen = v
                    break
            if chosen is None:
                voices = engine.getProperty("voices")
                if voices:
                    chosen = voices[0]
            if chosen is not None:
                engine.setProperty("voice", chosen.id)
                self._voice_name = chosen.name
            engine.setProperty("rate", self.rate)
            engine.setProperty("volume", self.volume)
            try:
                engine.stop()
                del engine
            except Exception:
                pass
            log.info("TTS ready (voice: %s)", self._voice_name)
            return True
        except Exception as exc:
            log.error("TTS init failed; voice output disabled: %s", exc)
            return False

    # ------------------------------------------------------------------
    def _worker(self) -> None:
        """Drain the queue, speaking each chunk on a fresh engine instance.

        Recreating the engine each call avoids the well-known pyttsx3 "second
        call hangs" bug on Windows.
        """
        import pyttsx3  # type: ignore

        while not self._stop_event.is_set():
            text = self._q.get()
            if text is None:
                break
            try:
                engine = pyttsx3.init()
                engine.setProperty("rate", self.rate)
                engine.setProperty("volume", self.volume)
                for v in engine.getProperty("voices"):
                    if v.name == self._voice_name:
                        engine.setProperty("voice", v.id)
                        break
                engine.say(text)
                engine.runAndWait()
                try:
                    engine.stop()
                except Exception:
                    pass
            except Exception as exc:
                log.error("TTS speak failed: %s", exc)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def speak(self, text: str) -> None:
        """Blocking helper that waits for the utterance to finish."""
        if not text or not self._available:
            return
        done = threading.Event()

        def _wait_then_set():
            self._q.put(text)
            # No clean per-item completion signal from pyttsx3 across instances;
            # poll the queue size as a coarse proxy.
            while not done.is_set():
                if self._q.empty():
                    done.set()
                else:
                    threading.Event().wait(0.05)

        threading.Thread(target=_wait_then_set, daemon=True).start()
        done.wait(timeout=60)

    async def speak_async(self, text: str) -> None:
        """Enqueue text for speech without blocking the event loop."""
        if not text or not self._available:
            return
        await asyncio.to_thread(self._q.put, text)

    async def speak_streaming(self, gen: AsyncIterator[str]) -> str:
        """Consume an async generator of token deltas and speak whole sentences.

        Returns the concatenated text so callers can persist or display it.
        """
        buffer = ""
        full = ""
        async for chunk in gen:
            full += chunk
            buffer += chunk
            # Strip <think>...</think> blocks emitted by reasoning models.
            visible = re.sub(r"<think>[\s\S]*?</think>", "", buffer)
            # Flush every complete sentence as soon as it lands.
            parts = SENTENCE_END_RE.split(visible)
            if len(parts) > 1:
                # All but the last are complete sentences.
                for sentence in parts[:-1]:
                    sentence = sentence.strip()
                    if sentence:
                        await self.speak_async(sentence)
                # Reset buffer to the trailing partial sentence.
                buffer = parts[-1]
        # Speak any tail.
        tail = re.sub(r"<think>[\s\S]*?</think>", "", buffer).strip()
        if tail:
            await self.speak_async(tail)
        # Strip thinking blocks from returned text too.
        return re.sub(r"<think>[\s\S]*?</think>", "", full).strip()

    def set_rate(self, wpm: int) -> None:
        """Update speaking rate for the next utterance."""
        self.rate = int(wpm)

    def set_volume(self, vol: float) -> None:
        """Update volume (0.0-1.0) for the next utterance."""
        self.volume = max(0.0, min(1.0, float(vol)))

    def stop(self) -> None:
        """Drain pending utterances; current one finishes."""
        try:
            while not self._q.empty():
                self._q.get_nowait()
        except Exception:
            pass

    def shutdown(self) -> None:
        """Signal the worker thread to exit."""
        self._stop_event.set()
        self._q.put(None)

    @property
    def info(self) -> dict[str, object]:
        """Status snapshot for the dashboard."""
        return {
            "available": self._available,
            "voice": self._voice_name,
            "rate": self.rate,
            "volume": self.volume,
        }
