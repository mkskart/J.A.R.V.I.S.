<div align="center">

# J.A.R.V.I.S.

### Just A Rather Very Intelligent System

**A local-first, privacy-respecting AI voice assistant that runs entirely on your machine.**

No cloud brain. No data leaving your PC. Your own Iron Man assistant — powered by open models.

<p>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%20%7C%203.11-3776AB?logo=python&logoColor=white">
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white">
  <img alt="LLM" src="https://img.shields.io/badge/Brain-Ollama-000000?logo=ollama&logoColor=white">
  <img alt="Offline" src="https://img.shields.io/badge/Privacy-100%25%20Local-22c55e">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-yellow">
</p>

</div>

---

## ✨ Overview

JARVIS listens for a wake word, understands you with offline speech recognition, thinks with a locally-hosted LLM, remembers past conversations, and acts — reading your email, checking your calendar, browsing the web, running system tasks, and pinging your phone. Everything runs on your hardware; the only things that touch the internet are the services *you* explicitly connect (Gmail, Calendar, Telegram).

```
🎙️  "Jarvis..."        →  wake word detected (Porcupine)
🗣️  "...what's on my calendar today?"
🧠  thinking            →  local LLM via Ollama
🔊  "You have three meetings, Sir. The first is at 10."
```

---

## 🚀 Features

| | Capability | Powered by |
|---|---|---|
| 🎙️ | **Wake-word activation** — hands-free, always listening | Picovoice Porcupine |
| 🗣️ | **Offline speech-to-text** | OpenAI Whisper |
| 🔊 | **Natural text-to-speech** | Windows SAPI (pyttsx3) |
| 🧠 | **Local LLM brain** — no API keys, no cloud | Ollama (`deepseek-r1:8b`) |
| 💾 | **Persistent memory** — remembers you across sessions | Mem0 + ChromaDB |
| 📧 | **Email** — read & send | Gmail API |
| 📅 | **Calendar** — view & create events | Google Calendar API |
| 🌐 | **Web browsing & automation** | browser-use + Playwright |
| 💻 | **System tasks & code execution** | Open Interpreter |
| 📱 | **Mobile alerts** | Telegram bot |
| 📊 | **Live web dashboard** | FastAPI + WebSockets |
| ⏰ | **Scheduled routines** — e.g. daily morning briefing | APScheduler |

---

## 🧩 Architecture

```
J.A.R.V.I.S./
├── jarvis.py            # Main entry point & orchestration loop
├── google_auth.py       # Google OAuth2 helper
├── config.yaml          # All settings (no secrets)
├── .env                 # Your secrets (never committed)
│
├── core/                # The "brain stem"
│   ├── brain.py         #   LLM reasoning & response generation
│   ├── memory.py        #   Long-term memory (Mem0/Chroma)
│   ├── context.py       #   Conversation context management
│   ├── voice_input.py   #   Wake word + Whisper STT
│   ├── voice_output.py  #   TTS
│   └── scheduler.py     #   Background scheduled tasks
│
├── tools/               # What JARVIS can *do*
│   ├── email_tool.py    │   calendar_tool.py
│   ├── browser_tool.py  │   interpreter_tool.py
│   └── telegram_tool.py
│
├── tasks/               # Scheduled routines (e.g. daily briefing)
├── dashboard/           # FastAPI web UI + WebSocket live view
└── data/                # Local state: memory db, logs, tokens (gitignored)
```

---

## 🛠️ Getting Started

### Prerequisites

- **Windows 10/11**
- **Python 3.10 or 3.11**
- **[Ollama](https://ollama.com/)** installed and running, with a model pulled:
  ```bash
  ollama pull deepseek-r1:8b
  ```

### Installation

```bash
# 1. Clone
git clone https://github.com/mkskart/J.A.R.V.I.S..git
cd J.A.R.V.I.S.

# 2. Run the setup script (creates venv, installs deps)
setup.bat

# 3. Add your secrets
copy .env.example .env
#    then edit .env with your keys (see below)
```

### Configuration

**`.env`** — your secrets (never committed):

| Key | Purpose | Where to get it |
|---|---|---|
| `PICOVOICE_ACCESS_KEY` | Wake-word engine | [console.picovoice.ai](https://console.picovoice.ai/) (free) |
| `TELEGRAM_BOT_TOKEN` | Mobile alerts | [@BotFather](https://t.me/BotFather) on Telegram |
| `TELEGRAM_CHAT_ID` | *(auto-detected on first message)* | — |

**Google (Gmail + Calendar):** download your OAuth credentials from the [Google Cloud Console](https://console.cloud.google.com/) and save them as `data/google_credentials.json`. The token is generated on first run.

**`config.yaml`** — everything else: model choice, voice settings, wake word, scheduler, timezone, dashboard port. Tweak freely.

### Run it

```bash
start_jarvis.bat
```

Then just say **"Jarvis"** and start talking. The dashboard opens at **http://localhost:8080**.

---

## 🔒 Privacy

JARVIS is **local-first by design.** The LLM, speech recognition, text-to-speech, and memory all run on your machine. The only outbound connections are to services you explicitly opt into (Google, Telegram) using your own credentials. Your `.env`, OAuth tokens, conversation memory, and logs live in `data/` and are **never** committed to this repository.

---

## 🤝 Contributing

Issues and pull requests are welcome. This is a personal project, so responses may be slow — but ideas are always appreciated.

## 📄 License

Released under the **MIT License** — see [`LICENSE`](LICENSE).

<div align="center">

---

*"Sometimes you gotta run before you can walk."*

Built with 🤍 for the love of Iron Man.

</div>
