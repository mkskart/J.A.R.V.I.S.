from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, File
from pydantic import BaseModel

from stt import transcribe
from router import process_command


class TextRequest(BaseModel):
    text: str


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Warm the Whisper model on startup so the first request isn't slow.
    from stt import warmup
    warmup()
    yield


app = FastAPI(title="J.A.R.V.I.S.", lifespan=lifespan)


@app.post("/voice")
async def handle_voice(audio: UploadFile = File(...)):
    text = await transcribe(audio)
    response = await process_command(text)
    return {"transcript": text, "response": response}


@app.post("/text")
async def handle_text(request: TextRequest):
    response = await process_command(request.text)
    return {"response": response}


@app.get("/health")
async def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
