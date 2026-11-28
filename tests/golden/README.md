# J.A.R.V.I.S. Golden Characterization Test Suite

## Purpose
This test suite provides characterization (golden snapshot) regression coverage for J.A.R.V.I.S. across all intent routing, execution paths, tool dispatches, memory injections, and security endpoints prior to Phase 5 C2 handler refactoring.

The suite captures the **exact observed behavior** of the current monolithic implementation so that during incremental refactoring into modular handler tables, any deviation from existing behavior is immediately caught.

---

## CRITICAL REFACTORING RULE

> [!CAUTION]
> **NEVER EDIT GOLDEN SNAPSHOT FILES TO MAKE A TEST PASS DURING REFACTORING.**
> Golden files (`tests/golden/cases/*.json`) represent the baseline contract of the system.
> If a test in `tests/golden/test_golden_suite.py` fails during a refactor:
> 1. Investigate the failure diff to identify the regression.
> 2. Fix the refactored code so that it matches the baseline behavior.
> 3. Golden files may **ONLY** be regenerated with explicit user review and approval.

---

## Directory Structure
```
tests/golden/
├── cases/                          # Golden JSON files per category
│   ├── 01_audit_and_long_commands.json       (15 cases)
│   ├── 02_voice_template_typed.json          (60 cases)
│   ├── 03_voice_template_voice.json          (60 cases)
│   ├── 04_greetings_and_chitchat.json        (20 cases)
│   ├── 05_definitions_and_calculations.json  (20 cases)
│   ├── 06_file_and_document_summaries.json   (26 cases)
│   ├── 07_memory_and_project.json            (20 cases)
│   ├── 08_system_tools_and_apps.json         (35 cases)
│   ├── 09_research_study_and_cse.json        (25 cases)
│   ├── 10_code_tasks.json                    (25 cases)
│   ├── 11_multiclause_and_dangling.json      (20 cases)
│   ├── 12_vision_routing.json                (15 cases)
│   └── 13_security_and_hud.json              (20 cases)
├── harness.py                      # Deterministic mock harness (LLM, vision, tools, network)
├── generator.py                    # Snapshot generator script
├── test_golden_suite.py            # Pytest test runner
└── README.md                       # This documentation
```

---

## Category Breakdown & Case Counts

| # | Category | File | Count | Description |
|---|---|---|---|---|
| 1 | Audit & Long Commands | `01_audit_and_long_commands.json` | 15 | Audit probes (S2, S3, H1, H2) & 3 multi-clause commands |
| 2 | Voice Template (Typed) | `02_voice_template_typed.json` | 60 | 55 phrases from manual voice template run as text |
| 3 | Voice Template (Spoken) | `03_voice_template_voice.json` | 60 | 55 phrases from manual voice template run as voice |
| 4 | Greetings & Small Talk | `04_greetings_and_chitchat.json` | 20 | Chit-chat, conversational turns, debugging commentary |
| 5 | Definitions & Calculations | `05_definitions_and_calculations.json` | 20 | Architectural, mathematical, algorithmic definitions |
| 6 | File & Document Summaries | `06_file_and_document_summaries.json` | 26 | 14 document/file queries + 12 conceptual queries |
| 7 | Memory & Project | `07_memory_and_project.json` | 20 | Remember, recall, forget, active project queries |
| 8 | System Tools & Apps | `08_system_tools_and_apps.json` | 35 | Reminders, timers, tasks, notes, monitor, storage, security, apps |
| 9 | Research, Study & CSE | `09_research_study_and_cse.json` | 25 | In-depth computer science, systems, networking topics |
| 10 | Code Tasks | `10_code_tasks.json` | 25 | Explanation, complexity analysis, review, generation |
| 11 | Multi-clause & Dangling | `11_multiclause_and_dangling.json` | 20 | Ordinal chains, conditionals, negative constraints, cut-offs |
| 12 | Vision Routing | `12_vision_routing.json` | 15 | Screen analysis, capture, attached & cached image queries |
| 13 | Security & HUD Endpoints | `13_security_and_hud.json` | 20 | Host/origin attacks, HUD bootstrap tokens, LAN auth, metrics |
| **Total** | | | **361** | **Full characterization suite** |

---

## Running the Golden Suite
To run the full golden suite:
```bash
venv\Scripts\pytest tests/golden/test_golden_suite.py -q
```
- Total test cases: **361**
- Execution time: **~69 seconds** (< 2 minutes hard constraint)
- Dependencies: **100% offline**, zero network calls, zero GPU/model calls.

---

## Regeneration Rules
If and only if an intentional behavioral change is approved by the user:
```bash
venv\Scripts\python tests/golden/generator.py
```
Regeneration will re-execute all 361 cases against the codebase in isolated test environments and overwrite `tests/golden/cases/*.json`. Always inspect `git diff tests/golden/cases/` before committing regenerated golden snapshots.
