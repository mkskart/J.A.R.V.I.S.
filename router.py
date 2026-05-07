from llm import llm_respond
from rag import retrieve_context, remember_conversation
from tools.music import handle_music
from tools.calendar_tool import handle_calendar
from tools.smart_home import handle_smart_home

INTENT_PATTERNS = {
    "music": ["play", "pause", "skip", "volume", "song", "music", "spotify"],
    "calendar": ["schedule", "meeting", "calendar", "remind", "appointment", "when is"],
    "smart_home": ["lights", "thermostat", "temperature", "turn on", "turn off", "dim"],
    "memory": ["remember", "what did", "last time", "you told me", "recall"],
    "general": [],
}


def classify_intent(text: str) -> str:
    text_lower = text.lower()
    for intent, keywords in INTENT_PATTERNS.items():
        if any(kw in text_lower for kw in keywords):
            return intent
    return "general"


async def process_command(text: str) -> str:
    if not text:
        return "I didn't catch that."

    intent = classify_intent(text)

    if intent == "music":
        return await handle_music(text)

    if intent == "calendar":
        return await handle_calendar(text)

    if intent == "smart_home":
        return await handle_smart_home(text)

    if intent == "memory":
        context = retrieve_context(text)
        return await llm_respond(text, context=context)

    context = retrieve_context(text)
    response = await llm_respond(text, context=context)
    remember_conversation(text, response)
    return response
