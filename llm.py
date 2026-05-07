import os

from groq import AsyncGroq

_client = AsyncGroq(api_key=os.environ.get("GROQ_API_KEY", ""))

MODEL = os.environ.get("JARVIS_MODEL", "llama-3.3-70b-versatile")

SYSTEM_PROMPT = """You are J.A.R.V.I.S., a personal AI assistant for Kartheek Mukkavilli.
You are helpful, precise, and slightly witty. Keep responses concise — this is a voice interface.
Always respond in 1-3 sentences unless asked for more detail."""


async def llm_respond(user_input: str, context: str = "") -> str:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}]

    if context:
        messages.append({
            "role": "system",
            "content": f"Relevant context from memory:\n{context}",
        })

    messages.append({"role": "user", "content": user_input})

    response = await _client.chat.completions.create(
        model=MODEL,
        messages=messages,
        max_tokens=200,
        temperature=0.7,
    )

    return response.choices[0].message.content.strip()
