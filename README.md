# J.A.R.V.I.S. 🤖

### Just A Rather Very Intelligent System

J.A.R.V.I.S. is a **local-first AI assistant** built to help with software development, studying, hackathons, productivity, system interaction, voice assistance, vision, and project management.

It combines **local Large Language Models, voice recognition, text-to-speech, computer vision, developer tools, Git integration, memory, workflows, and a futuristic web interface** into one unified AI assistant.

---

## 🚀 Features

### 🧠 AI Chat & Context

- Natural-language conversations
- Context-aware responses
- Conversation history and memory
- Intent-based request routing
- Follow-up understanding such as "this project", "this PDF", and "its status"

### 🤖 Multi-Model AI

J.A.R.V.I.S. automatically uses different local models depending on the task:

| Purpose | Model |
|---|---|
| General AI & conversation | `llama3.1:8b` |
| Coding & debugging | `qwen2.5-coder:7b` |
| Vision & image analysis | `llama3.2-vision:latest` |

All models run through **Ollama**.

### 💻 Developer Assistant

J.A.R.V.I.S. provides tools for:

- Code analysis
- Project analysis
- Debugging
- Git status and repository information
- Development environment checks
- File operations
- Terminal interaction
- Project health analysis
- Screen and OCR analysis

### 🎙️ Voice Assistant

Real-time voice interaction is supported using:

- **Native WebSockets** — real-time local audio communication
- **Faster-Whisper** — speech-to-text
- **Piper TTS** — text-to-speech

Voice states include:

`IDLE → LISTENING → THINKING → EXECUTING → VERIFYING → SPEAKING`

### 👁️ Vision

Using `llama3.2-vision`, J.A.R.V.I.S. can analyze:

- Images
- Screenshots
- Visual errors
- Diagrams
- Uploaded visual content

### 📄 Document Analysis

J.A.R.V.I.S. can process documents such as PDFs and answer questions based on their contents.

Example:

```text
Upload PDF
    ↓
Analyze document
    ↓
Ask questions
    ↓
Get contextual answers
````

### 🛡️ Safe System Actions

System actions use permission levels:

* **SAFE** — can execute directly
* **CONFIRM** — requires user confirmation
* **BLOCKED** — cannot be executed

J.A.R.V.I.S. is designed to verify actions instead of simply assuming that an operation succeeded.

### 🧩 Specialized Assistants

The project includes specialized assistants for:

* 👨‍💻 Development
* 🎓 CSE / Computer Science
* 📚 Study
* 🏆 Hackathons

### 🔄 Workflows

Built-in workflows include:

* Project Review
* Development Environment Preparation
* Exam Preparation
* Study Sessions
* Hackathon Assistance

### 🎨 Futuristic Interface

The frontend includes:

* Arc Reactor-inspired UI
* Voice activation
* Live conversation
* File uploads
* Image preview
* Markdown responses
* Code highlighting
* Assistant state indicators

---

## 🏗️ Architecture

```text
User
 │
 ▼
Frontend
 │
 ▼
FastAPI Backend
 │
 ├── Intent Router
 ├── Context Manager
 ├── Tool Registry
 └── LLM Orchestrator
          │
          ├── General Model
          ├── Coding Model
          └── Vision Model
                  │
                  ▼
                Ollama
```

### Voice Pipeline

```text
Microphone
    ↓
Browser Web Audio Capture & VAD
    ↓
Local WebSocket (/ws/conversation)
    ↓
Faster-Whisper (or Groq Whisper API)
    ↓
Intent + Context & Memory
    ↓
LLM (Ollama) / System Tools
    ↓
Piper TTS (Streaming WAV Chunks)
    ↓
Browser Web Audio Speaker Playback
```

> **Voice Architecture Note**: The voice pipeline runs 100% locally in-process over native WebSockets (`/ws/conversation`) with faster-whisper and Piper TTS. No external cloud or separate voice server is required.

---

## 🛠️ Technology Stack

| Category          | Technology            |
| ----------------- | --------------------- |
| Backend           | Python                |
| API               | FastAPI               |
| AI Runtime        | Ollama (`qwen3.5:4b` / `llama3.2-vision`) |
| General Model     | Qwen 2.5 / 3.5        |
| Coding Model      | Qwen 2.5 Coder        |
| Vision Model      | Llama 3.2 Vision      |
| Speech-to-Text    | Faster-Whisper        |
| Text-to-Speech    | Piper                 |
| Voice Transport   | Local WebSockets (`/ws/conversation`) |
| Frontend          | HTML, CSS, JavaScript |
| Markdown          | Marked                |
| Code Highlighting | Highlight.js          |
| OCR               | Tesseract             |
| System Monitoring | psutil                |
| Memory            | Unified Memory (SQLite) |

---

## 📁 Project Structure

```text
J.A.R.V.I.S/
│
├── main.py                     # Launcher facade
├── app/
│   ├── main.py                 # FastAPI application & security middleware
│   ├── pipeline.py             # Chat pipeline & intent coordination
│   ├── conversation/           # Conversation management
│   │   ├── handlers/           # Modular domain intent handlers (18 modules)
│   │   ├── meta_commands.py    # Zero-LLM exact phrase registry
│   │   ├── multi_clause.py     # Compound command executor & sequencer
│   │   ├── turn_context.py     # TurnContext & TurnResult data structures
│   │   └── turn_helpers.py     # Shared extraction & prompt helpers
│   ├── voice/                  # Voice assistance
│   │   ├── local_voice_service.py # Faster-Whisper + Piper in-process pipeline
│   │   └── voice_gate_pipeline.py # Utterance validation & safety gates
│   ├── core/                   # System context, session, network security
│   ├── memory/                 # Semantic unified memory & SQLite persistence
│   ├── tools/                  # Tool registry, permissions, terminal, git, OCR
│   ├── automation/             # Workflow engine & background reminders
│   └── ws/                     # WebSocket connection manager
│
├── frontend/                   # Futuristic HUD web interface
├── android_companion/          # Flutter companion mobile app
├── tests/
│   ├── golden/                 # 377-case golden characterization test suite
│   ├── unit/                   # Component-level unit tests
│   └── integration/            # Multi-turn end-to-end integration tests
├── requirements.txt            # Minimal, pruned Python dependencies
└── startup.bat                 # Single-click Windows startup
```

---

## ⚙️ Installation

### 1. Clone the repository

```powershell
git clone https://github.com/mithileashvs/J.A.R.V.I.S.git
cd J.A.R.V.I.S
```

### 2. Create virtual environment

```powershell
python -m venv venv
```

Activate it:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned
.\venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```powershell
pip install -r requirements.txt
```

### 4. Install Ollama models

Recommended models:
- **General Conversation**: `qwen2.5:7b` (recommended default) or `llama3.1:8b`
- **Code & Developer Tasks**: `qwen2.5-coder:7b`
- **Vision & Multimodal**: `llama3.2-vision:latest`

For hardware-constrained laptops (under 8GB VRAM), lightweight 3B/4B variants (`qwen2.5:3b` or `qwen3.5:4b`) are fully supported.

```powershell
ollama pull qwen2.5:7b
ollama pull qwen2.5-coder:7b
ollama pull llama3.2-vision:latest
```

Check installed models:

```powershell
ollama list
```

### 5. Local Voice Pipeline (Built-in)

The voice pipeline runs 100% locally via in-process **Faster-Whisper** (speech recognition) and **Piper TTS** (speech synthesis) connected over WebSockets (`/ws/voice`).
- Zero external server or cloud tokens required.
- Low-latency real-time streaming audio with automated barge-in and stop phrase detection.


### 6. Start J.A.R.V.I.S.

The backend serves the UI and the API on one port:

```powershell
python main.py
```

Open:

```text
http://localhost:8000
```

API health JSON (optional):

```text
http://localhost:8000/api
```

Or use the launcher (backend + browser):

```powershell
.\startup.bat
```

For frontend-only CSS previews you can still run `python -m http.server 3000` inside `frontend/` — `app.js` will call `http://localhost:8000` automatically.

---

## 🔐 Security

J.A.R.V.I.S. follows a **local-first architecture**.

Never commit:

* `.env` files
* API keys
* Passwords
* Access tokens
* Private credentials
* Model weights
* Databases
* Logs
* Virtual environments

The `.gitignore` file is configured to exclude common secrets, caches, databases, model files, logs, and generated files.

---

## 🧭 Design Principles

### Local First

Prefer local AI models and services whenever practical.

### Intent First

Understand the user's request before selecting a model or tool.

### Context Aware

Maintain awareness of the current project, files, documents, applications, and recent actions.

### Model Specialization

Use the appropriate AI model for general conversation, coding, or vision.

### Safe Execution

Sensitive operations require confirmation or are blocked.

### Verified Actions

Actions should be verified before being reported as successful.

### Modular Architecture

Assistants, tools, workflows, memory, and model routing are separated into maintainable modules.

---

## 🧪 Development Checks

Check Python syntax:

```powershell
python -m compileall -q .
```

Check frontend JavaScript:

```powershell
node --check frontend/app.js
```

Check Git:

```powershell
git status
```

---

## 🗺️ Future Development

Planned areas of improvement include:

* Improved voice and text pipeline integration
* Better context resolution
* Stronger action verification
* Advanced project intelligence
* Expanded developer automation
* Improved document and vision workflows
* More proactive assistance
* Enhanced memory
* Additional local AI models
* More comprehensive testing
* Expanded system interaction

---

## 🌟 Vision

The goal of J.A.R.V.I.S. is to build a **personal AI operating layer** that can understand the user's environment, reason about tasks, use appropriate tools, and assist with development, learning, productivity, and computer interaction.

```text
Understand
    ↓
Reason
    ↓
Select Model / Tool
    ↓
Execute
    ↓
Verify
    ↓
Respond
```

> **A personal AI assistant that runs on your machine, understands your context, and helps you get things done.**

---

## 🩺 System Diagnostics (Doctor)

Verify all dependencies, models, database integrity, network security, and voice components in one command:

```powershell
python scripts/doctor.py
# Or using PowerShell wrapper:
.\scripts\doctor.ps1
```

A clean system reports `[PASS]` for all 13 checks and exits with code 0:
- Python version & virtualenv
- Core dependencies (`fastapi`, `uvicorn`, `ollama`, `faster_whisper`, `ctranslate2`)
- `.env` configuration & hygiene (no deprecated keys, API key set)
- SQLite database integrity (`PRAGMA integrity_check`)
- Piper TTS model & Whisper STT device resolution
- Ollama service & `qwen3.5:4b` model responsiveness
- Token bootstrap & WebSocket communication

---

## 💾 SQLite Backup & Restore

Safely backup the unified memory SQLite database while the server is running without locks or corruption:

```powershell
# Create an online point-in-time backup in data/backups/
python scripts/backup_db.py

# Restore from a backup file (automatically creates pre-restore safety copy):
python scripts/backup_db.py --restore data/backups/jarvis_memory_backup_YYYYMMDD_HHMMSS.db
```

---

## 🛠️ Troubleshooting & Support

If you experience issues such as blank chat bubbles, vision timeouts, or missing GPU libraries, see our comprehensive guide:
👉 **[docs/troubleshooting.md](file:///c:/Users/USER/Desktop/J.A.R.V.I.S/docs/troubleshooting.md)**

Quick checklist:
1. **Ollama running?** Check `http://127.0.0.1:11434/api/tags`.
2. **Chat not displaying?** Press **`Ctrl + F5`** in the browser to refresh cached JavaScript.
3. **Run Doctor**: `python scripts/doctor.py`.

---

## 🔐 Security Model & Protections

J.A.R.V.I.S. implements defense-in-depth protections designed for local-first developer workstations:

- **Bootstrap Token Protocol**: Same-origin loopback endpoint (`/api/auth/token`) requires genuine loopback IP connection, matching `Host`/`Origin` headers, `Sec-Fetch-Site` restrictions, custom `X-Jarvis-Client: hud` client header, and IP rate limiting (30 req/min).
- **DNS Rebinding Guard**: Reject all non-whitelisted `Host` headers to prevent malicious websites from using DNS rebinding attacks.
- **Scope of Protection**:
  - **What it protects against**: Remote network attackers, malicious cross-site scripts in your browser, DNS rebinding attacks, and unauthorized LAN clients.
  - **What it does not protect against**: Other software, processes, or malware already executing with your user account privileges on the same physical laptop.

---

## ⚠️ Known Limitations

- **Hardware & Inference Speed**: On systems with NVIDIA GPUs in a lost or disabled state, inference automatically falls back to CPU execution. Generation latency may increase to 20–45s per response.
- **Context Budget**: Standard context window is unified to `num_ctx=2048` with a generation reserve to guarantee stability on 6GB VRAM and CPU environments.
- **Single Concurrent LLM Runner**: Ollama executes one generation request at a time; concurrent tool queries are queued.

---

## 👥 Contributors

Developed as the **J.A.R.V.I.S. project**.
Contributions, improvements, issues, and feature ideas are welcome.

---

## 📜 License

Add the project's chosen license here when the project is formally released as open source.
