import os
import tempfile
from typing import Optional

import whisper

_MODEL_NAME = os.environ.get("WHISPER_MODEL", "base.en")
_model: Optional["whisper.Whisper"] = None


def warmup() -> None:
    global _model
    if _model is None:
        _model = whisper.load_model(_MODEL_NAME)


def _get_model() -> "whisper.Whisper":
    if _model is None:
        warmup()
    return _model


async def transcribe(audio_file) -> str:
    content = await audio_file.read()
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        result = _get_model().transcribe(tmp_path, language="en", fp16=False)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    return result["text"].strip()
