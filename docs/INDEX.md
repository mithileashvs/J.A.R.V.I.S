# J.A.R.V.I.S. Documentation Index

This directory contains the active technical documentation, architecture specifications, and phase verification reports for J.A.R.V.I.S. (FastAPI + Ollama + SQLite, browser HUD, Flutter Android).

---

## 1. Phase Reports & Verification
- **[Phase 1 Report](file:///docs/phase1/PHASE1_REPORT.md)**: Speed, deterministic routing, memory limits, and baseline safety.
- **[Phase 2 Report](file:///docs/phase2/PHASE2_REPORT.md)**: Voice accuracy, Web Audio API VAD, and unified `run_turn` pipeline.
- **[Phase 3 Report](file:///docs/phase3/PHASE3_REPORT.md)**: Personality refinement, streaming token delivery, and main.py modularization.
- **[Phase 4 Report](file:///docs/phase4/PHASE4_REPORT.md)**: Memory engine (FTS5 SQL retrieval), document persistence, cross-device sync & timers, Android remote access hardening, quote verification, security auditing, and multi-clause sequential execution.
- **[Phase 4 Verification Matrix](file:///docs/phase4/VERIFICATION_MATRIX.md)**: Evidence-based verification matrix across all 19 system feature groups.

---

## 2. Architecture & Operational Protocols
- **[Cross-Device Synchronization Protocol](file:///docs/SYNC_PROTOCOL.md)**: High-watermark cursor sync (`GET /api/sync/changes`, `POST /api/sync/push`), soft-deletion tombstones, and Last-Write-Wins (LWW) conflict resolution across reminders, notes, and tasks.
- **[Remote Access Hardening](file:///docs/REMOTE_ACCESS.md)**: Guide for accessing J.A.R.V.I.S. off-LAN via secure reverse proxy (Tailscale / Cloudflare Tunnel / WireGuard) with bearer token auth and TLS.
- **[LAN Security Policy](file:///docs/LAN_SECURITY.md)**: Private subnet binding, host firewall rules, and token protections.
- **[Android Manual Verification Protocol](file:///docs/phase4/ANDROID_MANUAL_TESTS.md)**: Manual test matrix for physical Android device connectivity over LAN and cellular networks.

---

## 3. Archive
- Historical phase exploration, temporary debug scripts, and initial system audits have been archived under `archive/` (`archive/audits/`, `archive/scratch/`).
