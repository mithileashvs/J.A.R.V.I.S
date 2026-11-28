# J.A.R.V.I.S. Architecture & System Design

## 1. System Overview

J.A.R.V.I.S. is an offline-capable, local-first intelligent assistant built on a modular FastAPI backend, local Ollama LLMs, in-process Faster-Whisper and Piper speech engines, an interactive HUD frontend, and a Flutter companion mobile application.

```
+-------------------------------------------------------------------------+
|                                Clients                                  |
|   +-----------------------+     +-----------------------------------+   |
|   |   Web HUD (Browser)   |     |  Android Companion (Flutter/LAN)  |   |
|   +-----------+-----------+     +-----------------+-----------------+   |
+---------------|-----------------------------------|---------------------+
                | HTTP / WS                         | HTTP / HMAC Auth
+---------------v-----------------------------------v---------------------+
|                     FastAPI Backend (app/main.py)                       |
|   - Security Middleware: Host, Origin, Loopback, & Auth Checks          |
|   - Bootstrap Token & Authentication Gateways                           |
|   - Static File Server (commonpath traversal protected)                 |
+-----------------------------------+-------------------------------------+
                                    |
+-----------------------------------v-------------------------------------+
|                  Pipeline Orchestrator (app/pipeline.py)                |
|   - Pre-routing Voice Gates (mumble, stop, dangling, destructive)       |
|   - Exact-Phrase Meta Commands Dispatch (app/conversation/meta_commands)|
|   - Intent Classification (app/conversation/intent_router.py)           |
|   - Multi-Clause Decomposition & Sequencer (multi_clause.py)            |
|   - Unified Memory Injection (app/memory/unified_memory.py)             |
|   - Handler Dispatch Table (app/conversation/handlers/)                 |
+-----------------------------------+-------------------------------------+
                                    |
      +-----------------------------+-----------------------------+
      |                             |                             |
+-----v---------------+     +-------v-------------+     +---------v---------+
| Intent Handlers     |     | Voice Pipeline      |     | Security & Tools  |
| - git_handler       |     | - LocalVoiceService |     | - permissions     |
| - terminal_handler  |     | - Faster-Whisper    |     | - tool_registry   |
| - reminders_handler |     | - Piper TTS         |     | - file_ops        |
| - tasks_handler     |     | - voice_gate_pipe   |     | - terminal_tools  |
| - notes_handler     |     +---------------------+     +-------------------+
| - system_handler    |
| - code_handler      |     +---------------------+
| - project_handler   |     | Workflows Engine    |
| - ... (18 handlers) |     | - dev_env_prep      |
+---------------------+     | - project_review    |
                            | - exam_prep         |
                            +---------------------+
```

---

## 2. Conversation & Pipeline Architecture (`app/conversation/`)

The conversational subsystem isolates pipeline stages into discrete, testable components:

### Data Structures (`turn_context.py`)
- `TurnContext`: Encapsulates per-turn state (session ID, raw utterance, cleaned text, source, execution path, trace ID, timings).
- `TurnResult`: Represents the immutable turn outcome (response string, session ID, intent, execution path, timings, trace ID, timestamp, model used, fallback status, confirmation flags).

### Routing & Meta Commands
- `app/conversation/meta_commands.py`: Fast deterministic dictionary mapping ~40 exact user phrases (e.g. "what time is it", "who are you", "clear history") directly to responses with zero LLM overhead.
- `app/conversation/intent_router.py`: Rule-based deterministic classifier and lightweight LLM classification for resolving user intents into `Intent` enum values.

### Intent Handler Table (`app/conversation/handlers/`)
All domain operations are executed via specialized handlers mapped in the `HANDLERS` registry:

| Module | Intents Handled | Description |
|---|---|---|
| `git_handler.py` | `GIT` | Branch detection, change summaries, repository inspection. |
| `terminal_handler.py` | `TERMINAL` | Safe shell command dispatch with risk classification. |
| `reminders_handler.py` | `REMINDER` | Natural language time parsing, scheduling, listing. |
| `tasks_handler.py` | Task management | In-process task queuing and lifecycle tracking. |
| `notes_handler.py` | Semantic notes | Fact extraction and storage into unified memory. |
| `documents_handler.py` | Document QA | Attachment retrieval, document comparison, PDF QA. |
| `research_handler.py` | `WEB_SEARCH`, `RESEARCH` | Web lookup and summarized research compilation. |
| `study_handler.py` | `DSA`, `INTERVIEW` | CSE topics, algorithms, and technical interview mock. |
| `exam_handler.py` | `STUDY` | Interactive exam preparation and quiz flows. |
| `hackathon_handler.py` | `HACKATHON` | Ideation, tech stack planning, MVP scoping. |
| `devenv_handler.py` | `CODE_GENERATION`, `DEVELOPER_MODE` | Environment investigation and multi-file code tasks. |
| `memory_handler.py` | `PROJECT_MEMORY` | Project-specific facts, architecture, and issue records. |
| `system_handler.py` | `SYSTEM_*`, `APP_LAUNCH`, `APP_CLOSE` | OS monitoring, storage cleanup, application control. |
| `project_handler.py` | `PLANNING`, `PROJECT_ANALYSIS` | Project health audit and development environment setup. |
| `code_handler.py` | `CODE_ANALYSIS`, `CODE_EXPLANATION` | Static analysis, code explanation, lint review. |
| `debug_handler.py` | `DEBUG` | Guided error and stack trace diagnostics. |
| `file_handler.py` | `FILE_OPERATION` | Safe file read, preview, and manipulation. |
| `screen_handler.py` | `SCREEN_ANALYSIS` | OCR and active window context analysis. |

### Helpers & Multi-Clause Execution
- `app/conversation/turn_helpers.py`: Reusable extraction helpers (`_extract_app_name`, `_extract_topic`, prompt builders).
- `app/conversation/multi_clause.py`: Decomposes compound requests ("run tests and then commit changes") into atomic steps, evaluates non-zero exit codes, and coordinates sequential approval gates.

---

## 3. Voice Pipeline (Phase 4.7 Local Voice Service)

J.A.R.V.I.S. uses a 100% local, in-process voice pipeline without third-party cloud audio dependencies:

```
Microphone Audio (WAV/PCM)
            ↓ (WebSocket /ws/voice)
Faster-Whisper STT (Local in-process transcription)
            ↓
Voice Gate Pipeline (app/voice/voice_gate_pipeline.py)
   ├─ Low-confidence mumble rejection
   ├─ Emergency stop phrase interception ("stop", "cancel")
   ├─ Dangling / incomplete utterance detection
   └─ Destructive action read-back confirmation
            ↓
Pipeline Turn Execution (app/pipeline.py)
            ↓
Piper TTS (High-speed local voice synthesis)
            ↓ (WebSocket audio chunks)
Speaker / Headset Output
```

- **Zero Cloud Latency:** Audio synthesis and recognition operate entirely on CPU/CUDA locally.
- **Graceful Cloud Fallback:** When configured in `auto` TTS mode, the engine prioritizes local Piper and only falls back to Gemini TTS if local models are unavailable.

---

## 4. Security Architecture

1. **DNS Rebinding Protection:** The backend validates incoming `Host` and `Origin` headers, blocking non-loopback domains and arbitrary host headers with HTTP 400/403.
2. **SSRF Guard:** Web search and document fetching engines reject loopback, IPv6 mapped loopbacks (`[::ffff:127.0.0.1]`), and Carrier-Grade NAT (`100.64.0.0/10`) addresses, including 302 redirect targets.
3. **Sensitive File Boundary:** Terminal and file operations enforce confirmation and prevent unredacted dumps of `.env`, `id_rsa`, `.pem`, and certificate keys.
4. **LAN Mobile Authentication:** The Android companion uses an HMAC-SHA256 challenge-response exchange to acquire scoped session tokens without sending credentials in cleartext during network discovery.
5. **Static File Protection:** File endpoints employ `os.path.commonpath` verification to eliminate directory traversal risks.
