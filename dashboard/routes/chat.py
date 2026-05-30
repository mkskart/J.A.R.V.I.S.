"""WebSocket chat endpoint + REST helpers (speak / config).

Streaming flow:
1. Client sends `{"type": "user_message", "text": "..."}`.
2. Server picks intent, routes to tool or streams an Ollama response, and pushes
   deltas back as `{"type": "token", "text": "..."}` messages.
3. Server emits `{"type": "done", "text": "<full reply>"}` when complete.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect

log = logging.getLogger(__name__)

router = APIRouter()


@router.post("/api/speak")
async def api_speak(request: Request) -> dict:
    """Make Jarvis say something. JSON body: {text: str}."""
    ctx = request.app.state.context
    body = await request.json()
    text = (body.get("text") or "").strip()
    if not text:
        return {"ok": False, "reason": "no text"}
    if ctx.voice_out is None:
        return {"ok": False, "reason": "TTS unavailable"}
    await ctx.voice_out.speak_async(text)
    return {"ok": True}


@router.post("/api/config")
async def api_config(request: Request) -> dict:
    """Patch a small set of runtime-settable config values."""
    ctx = request.app.state.context
    body = await request.json()
    changed: dict[str, Any] = {}
    if "tts_rate" in body and ctx.voice_out is not None:
        ctx.voice_out.set_rate(int(body["tts_rate"]))
        changed["tts_rate"] = ctx.voice_out.rate
    if "tts_volume" in body and ctx.voice_out is not None:
        ctx.voice_out.set_volume(float(body["tts_volume"]))
        changed["tts_volume"] = ctx.voice_out.volume
    return {"updated": changed}


@router.websocket("/ws/chat")
async def ws_chat(ws: WebSocket) -> None:
    """Real-time streaming chat. See module docstring for protocol."""
    await ws.accept()
    ctx = ws.app.state.context

    async def send(obj: dict[str, Any]) -> None:
        try:
            await ws.send_text(json.dumps(obj))
        except Exception:
            pass

    await send({"type": "ready", "ts": datetime.utcnow().isoformat()})

    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if msg.get("type") != "user_message":
                continue

            user_text = (msg.get("text") or "").strip()
            if not user_text:
                continue

            ctx.state["voice_mode"] = "thinking"
            ctx.state["last_user_text"] = user_text
            ctx.push_chat("user", user_text)
            await _handle_user_text(ctx, user_text, send)
            ctx.state["voice_mode"] = "idle"
    except WebSocketDisconnect:
        log.info("Dashboard websocket disconnected.")
    except Exception as exc:
        log.exception("WebSocket error: %s", exc)


async def _handle_user_text(ctx, text: str, send) -> None:
    """Route user input to the right tool or stream a conversational reply."""
    brain = ctx.brain
    memory = ctx.memory

    # 1) Intent classification (cheap; fast model call).
    intent = "conversation"
    if brain is not None:
        try:
            intent = await brain.classify_intent(text)
        except Exception as exc:
            log.debug("classify_intent failed: %s", exc)
    await send({"type": "intent", "intent": intent})

    # 2) Tool dispatch — non-streaming tools return a string we then speak/show.
    handled = False
    reply: str = ""

    if intent == "browser_task" and ctx.browser is not None:
        reply = await ctx.browser.run_browser_task(text)
        handled = True
    elif intent == "system_task" and ctx.interpreter is not None:
        reply = await ctx.interpreter.run_system_task(text)
        handled = True
    elif intent == "email_task" and ctx.email is not None:
        reply = await _handle_email_intent(ctx, text)
        handled = True
    elif intent == "calendar_task" and ctx.calendar is not None:
        reply = await _handle_calendar_intent(ctx, text)
        handled = True
    elif intent == "task_management" and ctx.scheduler is not None:
        reply = _handle_task_management(ctx, text)
        handled = True
    elif intent == "memory_query" and memory is not None:
        reply = await memory.get_memory_summary()
        handled = True

    if handled:
        # Stream the canned reply as a single chunk for UI consistency.
        await send({"type": "token", "text": reply})
        await send({"type": "done", "text": reply})
        ctx.state["last_jarvis_text"] = reply
        ctx.push_chat("assistant", reply)
        if ctx.voice_out is not None:
            await ctx.voice_out.speak_async(reply)
        if memory is not None:
            await memory.add_memory(text, reply)
        return

    # 3) Default: stream a conversational reply with memory context.
    memory_context = ""
    if memory is not None:
        try:
            memory_context = await memory.format_memory_context(query=text)
        except Exception:
            memory_context = ""

    full_reply = ""
    if brain is None:
        full_reply = "(Brain offline — Ollama is not reachable.)"
        await send({"type": "token", "text": full_reply})
    else:
        try:
            gen = brain.chat_stream(
                messages=[{"role": "user", "content": text}],
                memory_context=memory_context,
            )
            # Branch the stream: deliver to WebSocket AND TTS sentence-buffer.
            async for delta in gen:
                full_reply += delta
                await send({"type": "token", "text": delta})
        except Exception as exc:
            full_reply = f"(Brain error: {exc})"
            await send({"type": "token", "text": full_reply})

    # Strip <think>...</think> blocks emitted by reasoning models.
    import re
    visible = re.sub(r"<think>[\s\S]*?</think>", "", full_reply).strip()
    await send({"type": "done", "text": visible})
    ctx.state["last_jarvis_text"] = visible
    ctx.push_chat("assistant", visible)
    if ctx.voice_out is not None and visible:
        await ctx.voice_out.speak_async(visible)
    if memory is not None:
        try:
            await memory.add_memory(text, visible)
        except Exception as exc:
            log.debug("memory.add_memory failed: %s", exc)


async def _handle_email_intent(ctx, text: str) -> str:
    if "send" in text.lower():
        return (
            "To send mail, sir, please use the dashboard form — I don't yet parse "
            "recipients from free text."
        )
    items = await ctx.email.get_unread_emails(max_results=5)
    if not items:
        return "Inbox is clear, sir."
    lines = [f"- {e['subject']} — {e['from']}" for e in items]
    return f"You have {len(items)} unread:\n" + "\n".join(lines)


async def _handle_calendar_intent(ctx, text: str) -> str:
    if "today" in text.lower():
        events = await ctx.calendar.get_todays_events()
    else:
        events = await ctx.calendar.get_upcoming_events(days=7)
    return ctx.calendar.format_events(events)


def _handle_task_management(ctx, text: str) -> str:
    jobs = ctx.scheduler.get_job_status()
    if not jobs:
        return "No tasks are registered."
    lines = []
    for j in jobs:
        when = j.get("next_run") or "(unscheduled)"
        flag = "on" if j.get("enabled") else "off"
        lines.append(f"- {j['name']} [{flag}] next: {when}")
    return "\n".join(lines)
