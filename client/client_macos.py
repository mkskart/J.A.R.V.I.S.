"""Voice client. Records mic input until silence, ships it to the FastAPI
backend, and speaks the response. Cross-platform via pyttsx3, but named
client_macos.py to match the deployment target."""

import asyncio
import os
import tempfile

import httpx
import numpy as np
import sounddevice as sd
import soundfile as sf

try:
    import pyttsx3
    _engine = pyttsx3.init()
except Exception:
    _engine = None

SAMPLE_RATE = 16000
CHANNELS = 1
SILENCE_THRESHOLD = 0.01
SILENCE_DURATION = 1.5
BLOCK_SIZE = 1024
SERVER_URL = os.environ.get("JARVIS_URL", "http://localhost:8000/voice")


def speak(text: str) -> None:
    if _engine is None:
        return
    _engine.say(text)
    _engine.runAndWait()


def record_until_silence() -> np.ndarray:
    chunks: list[np.ndarray] = []
    silent_chunks = 0
    voiced = False
    chunks_per_second = SAMPLE_RATE / BLOCK_SIZE
    silence_chunks_needed = int(SILENCE_DURATION * chunks_per_second)

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="float32") as stream:
        while True:
            chunk, _ = stream.read(BLOCK_SIZE)
            chunks.append(chunk.copy())

            if np.max(np.abs(chunk)) < SILENCE_THRESHOLD:
                silent_chunks += 1
                if voiced and silent_chunks >= silence_chunks_needed:
                    break
            else:
                voiced = True
                silent_chunks = 0

    return np.concatenate(chunks)


async def send_audio(audio: np.ndarray) -> str:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_path = tmp.name
    sf.write(tmp_path, audio, SAMPLE_RATE)

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            with open(tmp_path, "rb") as f:
                response = await client.post(
                    SERVER_URL,
                    files={"audio": ("audio.wav", f, "audio/wav")},
                )
        response.raise_for_status()
        return response.json().get("response", "")
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


async def main() -> None:
    print("J.A.R.V.I.S. online. Listening...")
    while True:
        audio = record_until_silence()
        try:
            response = await send_audio(audio)
        except Exception as e:
            print(f"Error: {e}")
            continue
        print(f"JARVIS: {response}")
        speak(response)


if __name__ == "__main__":
    asyncio.run(main())
