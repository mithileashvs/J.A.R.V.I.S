# Changelog

All notable changes to the J.A.R.V.I.S. project are documented in this file.

## [Stabilisation 2.8 - Phase 8: Production Readiness, Security Hardening & Verification] - 2026-12-04

### 1. Security Hardening, Cross-Transport Idempotency & Proxy Boundary (`app/core/device_trust.py`, `app/core/network_security.py`, `app/main.py`, `app/ws/conversation.py`, `app/api/tools.py`, `app/tools/tool_registry.py`)
- Upgraded `request_idempotency` in `app/core/device_trust.py` with canonical cross-transport operation scopes (`chat:turn`, `tools:run`), SHA-256 argument payload digests (`compute_idempotency_payload_hash()`, rejecting reused `request_id` with altered payload as `"payload_conflict"`), bounded pruning (`MAX_IDEMPOTENCY_ROWS = 2000`) recorded via a monotonic `idempotency_prune_watermark` in `device_trust_meta` that never evicts `'running'` or `'indeterminate'` rows, permanent retention of `'indeterminate'` records (no 24h TTL silent reset), and startup crash recovery (`recover_stale_idempotency_records()`).
- Added immediate pre-dispatch `device_trust.is_device_revoked()` enforcement inside `ToolRegistry.run_tool()` (`status: "unauthorized"`, `ActionState.CANCELLED`), and updated `/confirmations/{confirmation_id}` (`app/api/tools.py`) to call `permission_manager.consume_approved_confirmation()` before dispatching confirmed tool execution.
- Unified reverse-proxy boundary detection (`extract_proxy_context()`) across HTTP middleware and `/ws/conversation`, blocking `"desktop:loopback"` admin escalation whenever forwarding headers or `JARVIS_BEHIND_REVERSE_PROXY=true` are present.

### 2. Fail-Closed TLS Transport & Android Release Signing Hardening (`app/config.py`, `app/launcher.py`, `android_companion/android/app/build.gradle.kts`, `.env.example`, `android_companion/android/key.properties.example`)
- Added `ENABLE_TLS`, `TLS_CERT_FILE`, `TLS_KEY_FILE`, `BEHIND_REVERSE_PROXY`, `REQUIRE_TLS_FOR_REMOTE`, and fail-closed `get_tls_config()` validation in `app/config.py`, wired into `app/launcher.py` HTTPS health checks, browser URL launch, and `uvicorn` TLS termination.
- Replaced debug signing fallback on `release` builds in `android_companion/android/app/build.gradle.kts` with fail-closed external keystore loading (`key.properties` or `JARVIS_KEYSTORE_*` env vars), added `key.properties.example` and `.env.example` non-secret templates, and updated `.gitignore` to exclude populated `key.properties`.

### 3. Thinking-Mode Recovery & Voice Reliability (`app/ai/llm_orchestrator.py`, `app/ai/model_selector.py`, `app/ws/conversation.py`, `app/core/reference_resolver.py`)
- Added `_extract_message_parts()`, `_resolve_think_flag()`, capability-aware timeouts/budgets, `StreamingReasoningFilter` wiring in `stream_llm_tokens()`, and bounded automatic `think=False` recovery in both sync and streaming paths when thinking traces exhaust output budgets or time out — preserving `JAR-035`, `JAR-048`, zero `<think>` leakage, and `53.0 tok/s` speed on `qwen3.5:4b`.
- Resolved all 7 pre-existing voice failures by enforcing `manager.bind_session()` + `session_id=target_session` scoping on private `voice_transcript` and `voice_error` WebSocket emits (`app/ws/conversation.py`), keeping `validate_audio_container()` strict, and aligning legacy test fixtures.
- Replaced legacy `"would you like me to"` phrasing in `app/core/reference_resolver.py` and fixed `_LAST_CLIENT_TIMEOUT_ID` tracking in `app/ai/llm_orchestrator.py`.

### 4. SQLite Reliability, Online Backup & Restore (`app/memory/memory.py`, `app/memory/project_memory.py`, `app/automation/tasks.py`, `app/core/db_backup.py`, `tests/conftest.py`)
- Added dynamic `get_db_path()`, parent directory auto-creation, transient Windows open retries, `checkpoint_wal()`, `try ... finally: conn.close()` guards in `app/automation/tasks.py`, and `app.config.DB_PATH` test fixture sync in `tests/conftest.py`, eliminating intermittent combined-suite `unable to open database file` failures.
- Added `app/core/db_backup.py` implementing WAL-consistent `sqlite3.Connection.backup()` online snapshots, `PRAGMA integrity_check` / `foreign_key_check` / FTS5 integrity verification, SHA-256 bit-rot verification (explicitly documented as non-authenticating against tampering), symlink/identical-path guards, pre-restore active write-lock verification, runtime WAL/schema cache invalidation (`invalidate_runtime_db_caches()`), fail-closed `restore_backup()`, pre-restore snapshots, and `rollback_restore()`.

### 5. Comprehensive Verification & Test Fixes (`tests/`, `android_companion/test/`)
- Added Phase 8 test suites (`test_phase8_security_hardening.py`, `test_phase8_tls_and_mobile_e2e.py`, `test_phase8_reasoning_and_voice.py`, `test_phase8_database_recovery.py`, `phase8_connectivity_test.dart`), reconciled historical test failures (`test_launcher_no_shell_true`, `test_mid_stream_failure_resumes_without_duplicate`, `test_jar061_mandatory_db_init_failure_blocks_readiness`), and resolved all `9` Flutter test analyzer warnings (`No issues found!`, `188/188` Flutter tests passing, `2,119/2,119` Python tests passing, `600.24s` `3,180`-iteration stability run with zero errors).

## [Stabilisation 2.7 - Phase 7: Comprehensive Performance Optimization] - 2026-12-03

### 1. Inference, Startup & Token Streaming Latency (`app/main.py`, `app/ai/llm_orchestrator.py`, `app/conversation/turn_helpers.py`, `app/pipeline.py`)
- Calibrated `_warm_ollama()` timeout in `app/main.py` from `5.0s` to `15.0s` (measured cold load `3,999.75 ms` inside `_warm_ollama()` / `6.75s` cold CLI load on RTX 4050 `qwen3.5:4b`), moved `model_selector.check_model_availability()` off synchronous FastAPI `lifespan` startup into a background task (`_check_models_bg()`), and tracked/cancelled `_WARMUP_TASK` & `_MODEL_CHECK_TASK` on shutdown so interrupted startups leave zero orphaned workers. Cold FastAPI lifespan dropped from `2,220.72 ms` to `70.12 ms` (`-96.8%`; `2,088 ms -> 98.8 ms` in apples-to-apples `1b8b5a8` worktree runs).
- Guarded global `ollama._client._client.timeout` setup in `app/ai/llm_orchestrator.py` behind `_DEFAULT_CLIENT_TIMEOUT_CONFIGURED` to eliminate per-call global client mutation overhead.
- Cached `pytz.timezone("Asia/Kolkata")` once at module import (`_IST_TZ`) in `app/conversation/turn_helpers.py`.
- Replaced `asyncio.wait_for(..., timeout=0.1)` 10 Hz polling in `app/pipeline.py` (`_stream_tokens_async()`) with event-driven `asyncio.wait(..., return_when=asyncio.FIRST_COMPLETED)`, and passed `preloaded_history` into `_stream_llm_response()` to eliminate duplicate per-turn `get_history()` database queries.

### 2. SQLite, Memory & Session Endpoint Optimization (`app/core/device_trust.py`, `app/api/sessions.py`, `app/memory/unified_memory.py`, `app/memory/memory.py`, `app/automation/workflow_engine.py`)
- Added file-identity `(abspath, st_dev, st_ino)` schema/WAL initialization caches guarded against `st_size <= 0` empty/recreated DBs and `PRAGMA schema_version` mismatches across `device_trust.py`, `unified_memory.py`, `memory.py`, and `workflow_engine.py`, so temporary test databases, deleted/recreated files, and dropped schemas re-initialize safely (`unified_memory` repeat init dropped from `76.15 ms` mean to `1.83 ms`, `-97.6%`).
- Removed the duplicate unconditional `unified_memories` backfill scan inside `init_unified_memory_db()`, added FTS5 rebuild during `_ensure_schema_on_connection()` when `unified_memories_fts` is first created, and compared against `unified_memories_fts_docsize` row counts in `init_unified_memory_db()`.
- Added composite indexes (`idx_conversations_session_ts`, `idx_conversations_session_id`) in `app/memory/memory.py`, consolidated `save_message()` session creation onto a single SQLite connection, reused open cursors in `_derive_session_title()`, and added `_read_history_watermark(cursor)` preserving `unittest.mock.patch("memory.get_history_watermark")` mock compatibility.
- Added `authorize_sessions_batch()` in `app/core/device_trust.py` (single SQLite connection batch ownership/grant check with zero cross-request revocation cache) and replaced N-connection per-item authorization loops in `app/api/sessions.py` (`/history`, `/sessions`, `/sessions/previous`), reducing companion `GET /history?limit=50` mean latency from `2,702.06 ms` to `13.72 ms` (`-99.49%`).

### 3. Local Voice Pipeline & Non-UI Android Efficiency (`app/voice/voice_vocabulary.py`, `app/voice/local_voice_service.py`, `android_companion/lib/main.dart`, `android_companion/lib/services/sync_engine.dart`)
- Replaced subprocess git calls in `app/voice/voice_vocabulary.py` (`get_git_branch()`) with fast `.git/HEAD` reads, excluded generated build/cache directories (`build`, `.dart_tool`, `.gradle`, `.pytest_cache`, `.ruff_cache`, `data`, `logs`, `models`) in `get_project_files()`, and added a 30s `(root, max_files)` TTL cache for STT initial prompts.
- Set CPU Whisper thread allocation in `app/voice/local_voice_service.py` to `min(8, max(4, (os.cpu_count() or 8) - 2))` (`8` threads on 12-logical CPU), reducing synthetic Whisper `small.en` CPU `int8` STT mean latency from `4,298.01 ms` (`RTF 1.139`) to `1,590.13 ms` (`RTF 0.412`, `-63.0%`).
- Parallelized independent service initializations (`reminderService`, `noteService`, `voiceManager`) and sequential `FlutterSecureStorage` key reads in `android_companion/lib/main.dart` via `Future.wait`, and coalesced consecutive non-deleted remote notes and reminders into batched merge calls inside `android_companion/lib/services/sync_engine.dart`.
- Added reusable Phase 7 optimization safety regression suites (`tests/unit/test_phase7_optimization_safety.py`, `android_companion/test/phase7_sync_optimization_test.dart`).

## [Stabilisation 2.6 - Phase 6: Secure Android Companion Integration] - 2026-12-03

### 1. Desktop-Authorized Companion Pairing, Trust & Revocation (`app/core/device_trust.py`, `app/api/devices.py`, `app/core/network_security.py`)
- Added SQLite WAL-backed companion device trust store with short-lived, single-use, cryptographically random pairing challenges stored strictly as SHA-256 hashes, atomic `BEGIN IMMEDIATE` consumption, 5-attempt challenge lockout, and per-IP sliding-window brute-force rate limiting (`429`).
- Added `/api/devices/pair/challenge` (strictly local desktop loopback only), `/api/devices/pair/complete`, `/api/devices`, `/api/devices/{device_id}/revoke`, and `/api/devices/{device_id}/sessions/{session_id}/grant`.
- Enforced immediate device revocation checks across `resolve_request_principal()`, REST middleware, `/status`, `/ws/conversation`, `/tools/*`, `/confirmations/*`, `/history`, `/sessions*`, and active WebSocket socket termination (`manager.disconnect_principal`).
- Prevented loopback privilege escalation (`JAR-055`): loopback requests carrying `X-Jarvis-Device-ID` require explicit credential verification and resolve strictly to `device:companion:{device_id}` (never `"desktop:loopback"`).

### 2. Cross-Device Session, Confirmation & Workflow Isolation (`app/ws/manager.py`, `app/ws/conversation.py`, `app/api/sessions.py`, `app/api/tools.py`, `app/tools/permissions.py`, `app/main.py`, `app/pipeline.py`)
- Enforced server-side `principal_id` resolution and `check_principal_device_policy()` so distinct companion devices cannot read, export, clear, confirm, or bind across each other's sessions, and newly paired devices cannot inherit private desktop sessions unless explicitly authorized.
- Added `/api/workflows`, `/api/workflows/{workflow_id}`, and `/api/workflows/{workflow_id}/cancel` exposing Phase 5 step verification states (`verification_status`, normalized case handling in `_summarize_workflow()`), constraints, and safe cancellation strictly to authorized principals.
- Hardened revocation & execution races (`JAR-057`): `revoke_paired_device()` calls `permission_manager.revoke_pending_for_principal()`, and `PermissionManager.consume_approved_confirmation()` + `/confirmations/{id}/resolve` recheck `is_device_revoked()` immediately before execution.
- Added server-side durable request idempotency (`JAR-058`, `request_idempotency` SQLite table via `BEGIN IMMEDIATE`) across HTTP `/chat`, WebSocket `/ws/conversation` chat turns, and `/tools/run` keyed by `(principal_id, endpoint, request_id)` so retries and reconnects never duplicate side effects across server restarts or sockets.
- Preserved JAR-048 authoritative `app.config` cloud policy and private-memory restrictions on mobile `/chat`, `/chat/upload`, and WebSocket turns.
- Resolved Task J in `tests/integration/test_phase6_security_integration.py` (`test_workflow_a_text_desktop_action`) by passing explicit desktop principal and session ownership bindings and verifying replay/unowned rejection.
- Added module-scoped `_last_used_indices` cleanup fixture in `tests/golden/test_golden_suite.py` (`JAR-060`) so golden memory tests (`MEM-02/08/15/20`) pass deterministically regardless of prior suite execution order.

### 3. Non-UI Android Companion Security, WebSocket & Offline Hardening (`android_companion/`)
- Updated `AndroidManifest.xml` (`android:allowBackup="false"`) and `src/debug/AndroidManifest.xml` (removed conflicting `usesCleartextTraffic="true"`).
- Hardened `SecureStorageService` and `main.dart` startup to migrate legacy `jarvis_lan_token` into `FlutterSecureStorage` with read-back verification before scrubbing plaintext entries from `SharedPreferences`, and generate persistent opaque device/session IDs.
- Removed empty-token anonymous downgrade in `BackendClient.verifyServerIdentity()`, enforced explicit TLS `wss://` scheme verification when `useTls` is enabled (`JAR-056`), and added verified credential challenge-response (`proof` + per-device `device_proof`).
- Hardened `BackendClient` with TLS remote WebSocket support independently of LAN toggle, socket generation guard against stale callbacks, bounded exponential backoff with jitter, ping/pong heartbeat watchdog, bounded event deduplication cache, interrupted-stream state tracking (`_terminatedTraceIds` late-token suppression), client-side `requestId` propagation (`X-Request-ID`), structured `BackendErrorKind` error classification, session/workflow endpoints, `pairDevice()`, `logout()`, and safe offline mutation refusal.

## [Stabilisation 2.5 - Phase 5: Advanced Intelligence, Reasoning and Controlled Agentic Execution] - 2026-12-03

### 1. Structured Intent Decomposition & Discussion-vs-Execution Safety (`app/conversation/intent_router.py`, `app/conversation/multi_clause.py`)
- Added `StructuredIntent` and `analyze_structured_intent()` / `classify_structured()` extracting primary/secondary objectives, entities, referenced files/projects, operations, compound constraints (`NO_INSTALL`, `NO_DOWNLOAD`, `NO_MODIFY_FILES`, `NO_DELETE`, `NO_COMMIT_OR_PUSH`, `NO_EXECUTE_COMMANDS`), dependencies, ambiguity, risk levels, conditional clauses, and correction cues in `<1 ms` with zero extra LLM calls.
- Preserved `IntentResult` equality compatibility via `structured` (`compare=False`, `repr=False`).
- Expanded `_ACTION_EXPLANATION_PAT` and `_is_action_explanation_request()` to separate conceptual/hypothetical discussion (`"How would you..."`, `"Explain how you would..."`) from live execution.
- Added `NO_INSTALL` / `NO_DOWNLOAD` enforcement to `multi_clause.py` and expanded `parse_conditional_instruction()` (`if ... then ... else/otherwise`).

### 2. Multi-Turn Context Continuity & Cross-Session Project Isolation (`app/conversation/context_manager.py`, `app/core/session_context.py`, `app/core/reference_resolver.py`, `app/pipeline.py`)
- Isolated per-session active and previous project paths (`_session_projects`, `_session_prev_projects`, `get_previous_project_path()`) in `ContextManager`, preserving `session_id=None` backward compatibility.
- Added `get_session_state()` in `app/core/session_context.py` and wired session state + project context through `pipeline.py` into `reference_resolver.resolve()`.
- Added Section 8B resolution for current/previous/other projects, task continuation, approach reuse, and undo cues with explicit clarification prompts when antecedents are missing and safe Windows path substitution.

### 3. Bounded DAG Planning & Safe Tool Selection (`app/core/task_planner.py`, `app/conversation/handlers/project_handler.py`, `app/tools/tool_registry.py`, `app/tools/action_lifecycle.py`)
- Enriched `TaskStep` and `TaskPlan` (`step_id`, `dependencies`, `risk_classification`, `constraints`, `is_private`, `principal_id`, `session_id`, `reasoning_summary`) with `MAX_PLAN_STEPS = 10`, DFS cycle detection, path-safety verification, constraint checks, and authoritative `ToolRegistry` + `dynamic_classifier` validation in `validate_plan()` and `decompose_objective()`.
- Added `select_tool_for_objective()` in `app/tools/tool_registry.py` prioritizing read-only domain tools and refusing blind fallback to unrestricted shell execution.
- Added `verification_status` and `verification_evidence` tracking to `ActionRecord` and `ActionLifecycleManager.transition()`.

### 4. Controlled Execution, Verification & Bounded Recovery (`app/automation/workflow_engine.py`)
- Added `FailureCategory` taxonomy, `_NON_RETRYABLE_FAILURES`, `classify_failure()`, `validate_workflow()`, and `create_workflow_from_plan()`.
- Enforced dependency prerequisite skipping on failed/skipped upstream steps, workflow constraint validation, `PermissionManager.compute_fingerprint()` re-verification on mutated step arguments, real post-execution evidence verification (`_verify_tool_step_outcome()`), retry suppression for non-idempotent/permission/auth/argument/resource-exhaustion failures, `replan_count` limits, and `is_private` suppression in `_persist_workflow_memory()`.

### 5. Adaptive Routing, JAR-048 Propagation, Budgeting, Confidence & Injection Boundaries (`app/ai/model_selector.py`, `app/ai/llm_orchestrator.py`, `app/ai/prompt_budget.py`, `app/core/confidence.py`, `app/tools/code_analysis.py`)
- Added `TaskRouteProfile`, `is_cloud_route_authorized()`, and `select_route_profile()` adhering to 6 GB VRAM `DEFAULT_NUM_CTX = 2048` and `app.config` cloud authority.
- Propagated `local_only` and `privacy_classification` across `call_llm_with_fallback()`, `call_llm_with_meta()`, and `stream_llm_tokens()`.
- Added `analyze_long_instruction()` and expanded `_CONSTRAINT_RE` in `app/ai/prompt_budget.py`.
- Added `EvidenceType` and `evaluate_with_evidence()` in `app/core/confidence.py`.
- Framed non-snippet code/PDF/OCR inspection sources inside untrusted content boundaries in `code_analysis.build_explanation_prompt()`.

## [Stabilisation 2.4 - Phase 4: Intelligent Memory, Context Retrieval and Privacy] - 2026-11-28

### 1. Unified SQLite & FTS5 Architecture (Task A, E)
- **Local-First Zero-Vector Dependency**: Standardized the memory architecture on SQLite in WAL mode with FTS5 virtual indexing and zero external vector database dependencies (0 lines of ChromaDB, Pinecone, or FAISS).
- **Automated FTS5 Triggers**: Maintained real-time synchronization between base `unified_memories` table and `unified_memories_fts` index across insert, update, and delete actions.

### 2. Irrelevant Memory Rejection & No-Fallback Gating (JAR-021, Task Q)
- **Eliminated Unconditional Recency Fallbacks**: Removed unconditional recency fallbacks on non-empty queries. Unrelated queries return zero memory injections rather than polluting context with recent facts.
- **Multi-Token Query Protection**: Multi-token queries (>= 3 meaningful tokens) require at least 2 token matches or explicit key/subcategory match; accidental stem hits are eliminated.
- **Strict Relevance Threshold**: Gated memory context assembly on minimum relevance score >= 0.25, achieving 100.0% irrelevant query rejection.

### 3. Cascading Deletion & Coordinated Resource Cleanup (JAR-016, JAR-017, JAR-041, JAR-046, Task N)
- **Cascading Deletion Helpers**: Added `delete_document`, `delete_session_documents`, `delete_attachment`, `delete_session_attachments`, and `cleanup_attachment_file` in `app/memory/document_store.py`.
- **Path Confinement Verification**: Enforced `is_safe_attachment_path` resolving canonical paths inside `ATTACHMENTS_DIR` to prevent path traversal on physical file deletion.
- **Integrated Session History Clearing**: `clear_session_history` safely purges conversation records, session working memories, in-memory attachment caches, and disk attachments, while preserving durable long-term semantic memories and user notes.
- **Cryptographic Purge Authorization (JAR-046)**: Replaced predictable confirmation tokens with cryptographically secure, single-use, 60s short-lived confirmation tokens via `request_purge_confirmation()`, bound to authenticated principal identity and exact destructive operation. Predictable tokens (`CONFIRM_PURGE_<user_id>`), replay attempts, expired tokens, and cross-principal uses are strictly rejected.
- **Atomic User Purge**: Implemented coordinated removal where multi-table deletions commit under `BEGIN IMMEDIATE` prior to physical disk cleanup; filesystem cleanup errors are captured and reported in `filesystem_errors`.

### 4. Bounded Session Attachments & In-Flight Worker Protection (JAR-018, JAR-043, Task M, R)
- **Session & Global Limits**: Enforced hard limits: `MAX_DOCS_PER_SESSION = 5`, `MAX_SESSION_ATTACHMENT_BYTES = 25 MB`, and `MAX_GLOBAL_CACHE_BYTES = 100 MB` with automatic LRU eviction.
- **Ephemeral Image Replacement Cleanup**: Replaced image attachments in active sessions immediately unlink former disk files via `cleanup_attachment_file`.
- **TTL Disk Pruning**: Session eviction due to TTL (>1 hr) or cache limits triggers disk-level document and attachment cleanup.
- **Worker Reference Tracking**: Added `acquire_attachment_worker` and `release_attachment_worker` to protect in-flight document processing from premature eviction during concurrent turns.
- **Atomic Attachment Writes**: Formatted filenames with 128-bit UUID prefixes and used atomic replacement (`os.replace`) to avoid partial writes.

### 5. Collision-Proof Attachment and Session Identifiers (JAR-020, Task L)
- **SHA-256 Suffix Session Dirs**: Generated session directory names using `get_session_dir_name` with SHA-256 hashes to guarantee uniqueness and prevent directory traversal.
- **UUID-Prefixed Filenames**: Formatted attachment filenames with UUID prefixes (`{uuid[:8]}_{clean_name}`) to prevent file overwrites.

### 6. Bounded History Query Limits & DoS Prevention (JAR-019, Task P)
- **Centralized Limit Validation**: Created `validate_history_limit` in `app/memory/memory.py` to enforce minimum (1) and maximum (500) bounds.
- **REST API Gating**: Updated `/sessions/previous` and `/api/memory/search` to reject negative/zero limits with HTTP 400 and clamp excessive limits to 100.

### 7. Duplicate Prevention & Confidence-Weighted Conflict Resolution (Task F, G)
- **Deduplication on Insert**: Prevented duplicate memory accumulation in `save_memory` by updating existing rows on duplicate text rather than inserting redundant rows (0.0% duplicate rate).
- **Source & Confidence Gating**: Guaranteed user-provided facts supersede inferred facts, while lower-confidence inferred facts cannot overwrite higher-confidence user facts.

### 8. Context Budgeting & Project Isolation (Task H, I, O)
- **300-Token Injection Ceiling**: `assemble_context` guarantees injected memory blocks adhere to a <= 300 token budget (measured: 195 tokens on expanded benchmark).
- **Strict Project Isolation**: Enforced SQL-level separation of project-scoped memories (`project_id`), preventing cross-project context leakage while preserving global user preferences.
- **Cloud Transmission Privacy Invariant**: Blocked dispatch of private memory context to cloud providers, strictly preserving local-only execution.

### 9. Principal Isolation & Durable Forgetting (JAR-044, Task S)
- **Scoped User Deletions**: Added `user_id` parameter to `delete_memories_by_ids()` and `delete_by_key()` in `app/memory/unified_memory.py`, enforcing multi-tenant isolation and preventing cross-principal deletion.
- **FTS Real-Time Trigger Sync**: FTS deletion triggers (`unified_memories_ad`) immediately synchronize deletion from the virtual index, ensuring deleted memories never re-appear via FTS search or system reboot.
- **Sync Architecture Alignment**: Maintained Android multi-device sync compatibility (tombstones for notes and reminders) alongside durable physical erasure for semantic memories and attachments.

### 10. WebSocket Streaming Reliability & Production Auth Hardening (JAR-045, JAR-047)
- **Missing Module Import Fix**: Restored missing `import json` in `app/ws/conversation.py`, eliminating `NameError` on incoming WebSocket chat frames.
- **Production Loopback Hardening**: Removed test-specific hosts (`testserver`, `testclient`) from production `loopback_hosts` and `_is_host_allowed` in `app/core/network_security.py`. Isolated test fixtures in `tests/conftest.py` supply dependency-injected test validators without weakening production boundaries.
- **Fail-Fast Streaming Test Helpers**: Bounded WebSocket stream receive loops to 50 frames with immediate assertion failures on terminal error frames (`chat_error`, `auth_error`), eliminating indefinite hangs.
- **Verified Streaming Suite**: 100% passing tests in `tests/unit/test_chat_streaming.py` across wire protocol, fast-path emission, and cancellation.

### 11. Comprehensive Cloud Privacy & Context Protection (JAR-042, Task 3)
- **Multi-Format Memory Privacy Gating**: Broadened `_PRIVATE_CONTEXT_SIGNATURES` in `app/ai/gemini_provider.py` to intercept alternative memory headers (`Recalled Preferences`, `Retrieved Facts`, `User preferences:`, `Notice: The following items are recalled context`), uploaded document contents, base64 image data, credentials, and stored prompt injections.
- **Strict Outbound Interception**: Verified direct cloud requests and local-to-cloud fallbacks refuse dispatch and safely fail open to local Ollama on privacy violations.

### 12. Expanded 115-Query Evaluation & Benchmark (JAR-040, Task T)
- **Comprehensive Category Coverage**: Evaluated 115 synthetic queries across 12 distinct categories (100 target queries, 15 control queries).
- **Benchmark Metrics**: Achieved 94.0% Recall@3, 76.0% Precision@1, 57.3% Result-Precision (1.64 returned items/query), 100.0% irrelevant query rejection, and 2.51 ms mean latency.
- **Subcategory Gating**: Gated subcategory boosts on query token overlap or single-token browse queries, eliminating cross-category false positives.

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
