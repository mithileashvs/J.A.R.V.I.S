# Changelog

All notable changes to the J.A.R.V.I.S. project are documented in this file.

## [Stabilisation 2.3 - Phase 3: Core Engine Stability and Runtime Reliability] - 2026-11-28

### 1. AI Streaming Startup and Mid-Stream Failure Recovery (JAR-003)
- **Resolved Pre-Initialization UnboundLocalError**: Initialized `emitted_parts = []` prior to the `try` block in `stream_llm_tokens` within `app/ai/llm_orchestrator.py`. Startup model failures cleanly invoke `call_llm_with_fallback` without crashing.
- **Robust Mid-Stream Disconnect Recovery**: Mid-stream iterator exceptions return partially emitted tokens and cleanly attempt fallback completion without duplicating text.
- **Single Terminal Event Emission**: Guaranteed WebSocket handlers emit exactly one terminal state (`chat_stream_end`, `chat_stream_cancelled`, or `chat_error`).

### 2. Strict Context-Window Budgeting & Hard Ceilings (JAR-005)
- **Hard Context Ceiling Enforcement**: `fit_messages()` in `app/ai/prompt_budget.py` guarantees `prompt_tokens_est <= max_tokens - reserved_for_generation`, preventing Ollama `num_ctx = 2048` context window overruns.
- **System Instruction Protection**: Added system prompt budgeting to prevent bloated auxiliary context from squeezing generation budget.
- **Constraint Retention**: Preserved active user constraints and negative rules from dropped history turns in the user block.
- **Graceful Oversized Input Truncation**: Bounded oversized user messages with explicit truncation indicators.

### 3. WebSocket Delivery Reliability & Slow Client Isolation (JAR-009)
- **Concurrent Broadcast Delivery**: Replaced sequential client delivery in `ConnectionManager.broadcast` with `asyncio.gather`, delivering concurrently to all targets.
- **Slow Client Isolation**: Wrapped each socket delivery in `asyncio.wait_for(ws.send_json(data), timeout=2.0)`, ensuring slow or congested clients cannot delay fast clients.
- **Per-Connection Lock Serialization**: Added `self._connection_locks[ws]` to serialize concurrent events and prevent Starlette ASGI race conditions on the same socket.
- **Automatic Dead Connection Pruning**: Dead, timed-out, or disconnected sockets are immediately evicted from active connections and session mappings.

### 4. Database Concurrency & Persistence Hardening (Task G)
- **Universal SQLite WAL Mode**: Standardized `get_connection()` in `app/memory/unified_memory.py` to set `PRAGMA journal_mode = WAL;`, `PRAGMA synchronous = NORMAL;`, `PRAGMA busy_timeout = 5000;`, and `timeout = 10.0`.
- **Concurrency Verification**: Validated concurrent writes from multiple asynchronous threads without `database is locked` OperationalErrors.

### 5. Centralized Resource Concurrency Bounds (Task E)
- **RTX 4050 6GB VRAM Protection**: Created `app/core/concurrency.py` defining semaphores and context managers:
  - `LocalInferenceGuard`: Throttles concurrent local Ollama inferences to at most 2.
  - `CloudInferenceGuard`: Throttles concurrent cloud API calls to at most 4.
  - `DocProcessingGuard`: Throttles concurrent document extractions to at most 2.
  - `VoiceProcessingGuard`: Throttles concurrent voice operations to at most 2.

### 6. Document & Attachment Processing Reliability (JAR-022, JAR-028)
- **Hard 25MB Upload Ceiling**: Enforced `MAX_UPLOAD_BYTES = 25 * 1024 * 1024` on all file upload endpoints.
- **15-Second Processing Timeout**: Wrapped document extraction in 15-second timeouts with descriptive failure notices.
- **Windows-Safe Tempfile Cleanup**: Safe `os.remove` wrapped in exception handlers in `app/main.py` finally blocks to prevent Windows file-lock crashes.

### 7. Voice Pipeline Stability & Failure Isolation (Task I, M)
- **Graceful Degradation on Voice Failure**: REST voice endpoints (`/api/voice/transcribe`, `/api/voice/synthesize`) catch model unavailability and return HTTP 503 rather than crashing the backend. Text chat remains 100% operational.

### 8. Diagnostics & Credential Redaction (Task L)
- **Global Error Sanitization**: Registered global `HTTPException` and `Exception` handlers on FastAPI `app` in `app/main.py` using recursive `redact_sensitive_data` to ensure tokens, keys, and credentials are never exposed in error responses.

### 9. Background Tasks & Scheduler Resilience (Task J)
- **Duplicate Prevention**: `TaskManager.start_task` checks for existing identical running tasks and returns the active task instead of spawning duplicates.

## [Stabilisation 2.2 - Phase 2: Terminal and Workstation Autonomy Hardening] - 2026-11-28

### 1. Process Ownership and Safe Launcher Recovery (JAR-006)
- **Trusted Runtime PID Management**: Created `app/core/process_guard.py` writing `.jarvis/run/jarvis.pid` on startup in `app/main.py` lifespan and cleaning it up at shutdown.
- **Process Ownership Verification**: Implemented `verify_jarvis_process(pid)` to inspect process name, cmdline (`app.main:app`, `launcher.py`), executable path in project virtualenv, and creation timestamps before any recovery attempt.
- **Protection for Unrelated Processes**: `free_port_if_stale` in `app/launcher.py` strictly refuses to terminate foreign processes occupying the port, printing clear diagnostics and aborting safely without killing user applications.
- **Graceful Shutdown Before Force-Kill**: Verified J.A.R.V.I.S. processes are first sent graceful termination requests (`taskkill /PID <pid>`), with a 3.0s bounded wait before force termination (`taskkill /F /T /PID`).

### 2. Argument-Aware Command Classification (JAR-011)
- **Fine-Grained Git Classification**: Removed blanket `"git"` entry from `_SAFE_COMMANDS`.
- **Branch Mutation Protection**: Only bare `git branch` and read-only listing flags (`-a`, `-r`, `-v`, `--list`, `--show-current`, etc.) are SAFE. Branch creation (`git branch <name>`), deletion (`-d`), and rename (`-m`) require explicit CONFIRM. Force branch deletion (`-D`) is DANGEROUS.
- **Remote & Config Mutation Protection**: Bare `git remote` and `git remote -v` are SAFE; mutating subcommands (`add`, `rename`, `remove`, `set-url`) require CONFIRM. Read-only `git config` queries are SAFE; configuration modifications require CONFIRM.

### 3. Canonical Command Representation & Tokenizer Consistency (JAR-029)
- **Platform-Native Tokenizer**: Implemented `parse_command_tokens` in `app/tools/terminal_tools.py` using `ctypes.windll.shell32.CommandLineToArgvW` on Windows, preserving literal backslashes in Windows file paths (`C:\temp\file.txt`) without consuming `\t` or `\r` as escape sequences.
- **CanonicalCommand Dataclass**: Structured representation binding executable, args, canonical working directory, resolved targets, adapter, permission level, reason, principal ID, session ID, and confirmation ID.
- **Shared Representation**: `classify_command` and `run_command` operate on the exact same token sequence without re-parsing or quoting discrepancies.

### 4. Bounded Subprocess Execution & Stream Drain (JAR-030)
- **Bounded Stream Reading**: `_read_stream_bounded` collects up to 1MB in 64KB chunks; subsequent bytes are drained/discarded to prevent OS pipe buffer deadlocks while strictly bounding memory consumption.
- **Process-Tree Cleanup**: `run_command` executes process tree termination (`taskkill /F /T /PID`) on timeout to prevent orphaned background child processes.
- **Concurrency Throttle**: Bounded simultaneous subprocess executions using `_SUBPROCESS_SEMAPHORE = asyncio.Semaphore(5)`.

### 5. Working-Directory Security Enforcement (JAR-031)
- **CWD Canonicalization**: Updated `classify_command(command, cwd=None)` to canonicalize `cwd` and evaluate relative file path arguments against `cwd` before path safety checks.
- **Context Forwarding**: Dynamic classifiers in `app/tools/tool_registry.py` (`_classify_terminal_command`, `_classify_background_command`) extract and forward `cwd` to `classify_command`.

### 6. Subprocess Environment Allowlist Standardized (JAR-032)
- **Universal Allowlist Adoption**: Passed `get_sanitized_subprocess_env()` across all child-process creation points in `app/automation/background_tasks.py`, `app/automation/proactive_engine.py`, `app/projects/system_health.py`, `app/conversation/handlers/file_handler.py`, and `app/main.py`.

### 7. Windows Shell Adapter Restrictions (JAR-033)
- **Metacharacter Rejection in Builtins**: `_adapt_tokens_for_platform` inspects tokens passed to `cmd /c` builtins (`echo`, `dir`, `type`, `cat`) and strictly rejects any token containing `&`, `|`, `;`, `>`, `<`, `^`, or `%`.

### 8. Action Lifecycle, Backup Retention & Result Verification (Tasks I, J, K, L)
- **Expanded Lifecycle State Machine**: Added `PROPOSED`, `AUTHORIZED`, `RUNNING`, `REJECTED`, `ROLLED_BACK` states to `app/tools/action_lifecycle.py` with atomic transitions and replay prevention.
- **Backup Metadata & Retention Pruning**: `_create_file_backup` computes pre-modification SHA-256, writes `backup_meta.json`, and prunes oldest backups when project backups exceed 50.
- **Safe Rollback**: `rollback_fix` verifies file integrity and avoids redundant overwrites if the file is already in the backup state.
- **Git Result Verification**: `execute_git_state_change` verifies real exit codes and confirms branch creation via `git rev-parse --verify`.
- **Scoped Audit Retrieval**: `get_audit_trail` enforces principal and session isolation boundaries.

## [Stabilisation 2.1 - Phase 1: Security & Authentication Hardening] - 2026-11-27

### 1. Unified Authentication Architecture (JAR-010)
- **Centralized Deterministic Authentication**: Unified HTTP and WebSocket security policy in `app/core/network_security.py` and `app/ws/conversation.py`.
- **Fail-Closed Loopback Checks**: Fails closed on empty, null, or whitespace client addresses; non-loopback requests (LAN, remote, unknown addresses) strictly require valid Bearer token authentication regardless of whether `ENABLE_LAN` is True or False.
- **Constant-Time Verification**: Enforced constant-time comparison via `hmac.compare_digest` with encoded UTF-8 bytes to defend against timing attacks. Rejects malformed authorization headers.

### 2. Filesystem Boundary Hardening (JAR-001, JAR-004)
- **Commonpath Enforced**: Refactored `app/security/path_security.py` with case-normalized `os.path.commonpath`, eliminating sibling prefix confusion (`/base` matching `/base-secret`).
- **Windows Device Name Blocking**: Prohibited all DOS/Windows reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1-9`, `LPT1-9`) across all file extensions.
- **Absolute Path & Symlink Traversal Protection**: Enforced strict root boundaries across canonical and real resolved paths, preventing symlink escapes.

### 3. Confirmation Ownership & Approval Security (JAR-002, JAR-012)
- **Session-Scoped Storage**: Scoped pending confirmations to their requesting session; separate sessions receive isolated confirmation IDs.
- **Atomic Single-Use State Machine**: Protected `PermissionManager` with `threading.Lock()` to prevent race conditions during concurrent approval attempts and eliminate replay attacks.
- **Ownership & Pre-Execution Verification**: In `app/api/tools.py`, verified caller session ownership and re-evaluated tool permission level immediately prior to execution.

### 4. WebSocket Session Isolation (JAR-009, JAR-013, JAR-026)
- **Session-Aware Routing**: Upgraded `ConnectionManager` in `app/ws/manager.py` with explicit session binding and cleanup.
- **Private Event Scoping**: Routed private events (`token`, `chat_token`, `message`, `confirmation_request`, `voice_transcript`, `tool_result`) strictly to bound session connections, preventing cross-session message leakage.
- **Fail-Closed Broadcasting**: Unbound private events fail closed when multiple clients are connected.

### 5. Cloud Privacy & Subprocess Sanitization (JAR-007)
- **Expanded Sensitive Detection**: Detects API keys, GitHub tokens, AWS keys, private SSH keys, database URLs, and system paths before cloud transmission in `app/ai/gemini_provider.py`.
- **Subprocess Environment Sanitization**: Strips master tokens, cloud API keys, mail credentials, and database secrets in `get_sanitized_subprocess_env()` before spawning child processes in `terminal_tools.py` and `tools.py`.

### 6. Backend Resource Protection (JAR-008)
- **Streamed Upload Limits**: Implemented 64KB chunked reading up to a 25MB max cap in `/chat/upload` (HTTP 413 on overflow).
- **Voice Payload Limits**: Enforced 15MB cap on `/api/voice/transcribe` and 2,000 characters cap on `/api/voice/synthesize` (HTTP 413 on overflow).
- **WebSocket Frame Cap**: Enforced 1MB maximum size limit on incoming WebSocket frames.

### 7. Android Companion Network Security (JAR-015)
- **Strict Origin & Downgrade Guard**: Validates `(scheme, host, port)` in `GuardedHttpClient` (`cleartext_guard.dart`).
- **Case-Insensitive Header Stripping**: Drops `Authorization`, `Cookie`, and `Proxy-Authorization` headers on any cross-origin redirect or HTTPS to HTTP downgrade.
- **Circular Redirect Detection**: Detects and rejects redirect loops with cycle tracking.

## [Phase 5 Cleanup & Architecture Refactor] - 2026-11-16

### 1. In-Process Voice Pipeline & LiveKit Deprecation
- **Removed LiveKit**: Entirely deprecated and removed external LiveKit server dependencies, tokens, and workers.
- **In-Process Speech Engine**: Canonicalized `LocalVoiceService` powered by `faster-whisper` for local speech-to-text and `piper-tts` for high-fidelity offline voice synthesis.
- **Native WebSocket Transport**: Connected clients to `/ws/voice` for streaming bidirectional audio, eliminating intermediate cloud media brokers.
- **Voice Safety Gate**: Extracted `app/voice/voice_gate_pipeline.py` providing low-confidence mumble filtering, instant cancellation on stop phrases ("stop", "cancel"), incomplete/dangling utterance detection, and destructive command read-back gates.

### 2. Dependency Pruning & Security Hardening
- **Pruned Unused Packages**: Removed `duckduckgo_search`, `sounddevice`, `aiofiles`, `pydantic-settings`, and `PyJWT` from dependencies after eliminating all unused call sites.
- **HUD Authentication Hardening**: Added required custom client header (`X-Jarvis-Client: hud`), loopback verification, and rate limiting (30 requests/minute) to `/api/auth/token` bootstrap endpoint to defend against DNS rebinding and cross-site request forgery.
- **Security Boundaries**: Verified strict host/origin validation, SSRF private IP and redirect protections, path traversal defenses (`os.path.commonpath`), and sensitive file command protections (`.env`, `id_rsa`).

### 3. Golden Characterization Test Suite (`tests/golden/`)
- Built an extensive 377-case golden snapshot suite characterizing real pipeline responses across 14 categories:
  - Greetings, persona tone, and small talk
  - Audit reproducibility probes
  - System commands, monitoring, and app launching
  - Developer, code analysis, debugging, and Git operations
  - Academic, study, DSA, and exam preparation flows
  - File operations and document intelligence
  - Security boundaries, HUD auth, and voice safety gates
- Guaranteed 100% deterministic test execution with zero live LLM or network dependency.

### 4. Modular Pipeline & Conversation Refactoring (`app/conversation/`)
- **Decomposed Monolith**: Refactored `app/pipeline.py` into dedicated, single-responsibility modules:
  - `app/conversation/handlers/`: Extracted 18 domain handlers (`git_handler`, `terminal_handler`, `reminders_handler`, `tasks_handler`, `notes_handler`, `documents_handler`, `research_handler`, `study_handler`, `exam_handler`, `hackathon_handler`, `devenv_handler`, `memory_handler`, `system_handler`, `project_handler`, `code_handler`, `debug_handler`, `file_handler`, `screen_handler`).
  - `app/conversation/handlers/__init__.py`: Declarative `HANDLERS` dispatch registry.
  - `app/conversation/meta_commands.py`: Fast exact-phrase registry routing ~40 commands with zero LLM calls.
  - `app/conversation/turn_context.py`: Canonical `TurnContext` and `TurnResult` data classes.
  - `app/conversation/turn_helpers.py`: Shared extraction and prompt formatting helpers.
  - `app/conversation/multi_clause.py`: Compound command execution and exit code handling.
- **Clean Imports & Re-exports**: Migrated all unit/integration tests to import directly from real modules, purging dozens of test-only re-exports in `app/main.py`.

### 5. Automated Verification Tooling
- Introduced `scripts/check_all.ps1` to execute all verification layers sequentially:
  1. Audit reproducibility probes (`audit_scripts/run_probes.py`)
  2. Golden characterization test suite (`tests/golden/`)
  3. Flutter companion test suite (`android_companion/test/`)
  4. Full Pytest test suite (`pytest -q --ignore=tests/golden`)
