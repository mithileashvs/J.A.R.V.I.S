"""
tests/golden/generator.py - Golden Characterization Test Generator.

Executes ~350 representative cases across 13 functional categories against
the current J.A.R.V.I.S. codebase (using mocked LLM and tools in tests/golden/harness.py)
and saves the observed snapshots into tests/golden/cases/*.json.
"""

import os
import sys
import json
import time
import csv
import re
from pathlib import Path
from typing import Dict, Any, List

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.golden.harness import execute_case

CASES_DIR = REPO_ROOT / "tests" / "golden" / "cases"
CSV_PATH = REPO_ROOT / "reports" / "manual_55_case_voice_template.csv"


def load_voice_template_phrases() -> List[str]:
    """Load the 55 spoken phrases from manual_55_case_voice_template.csv."""
    phrases = []
    if not CSV_PATH.exists():
        raise FileNotFoundError(f"Missing {CSV_PATH}")
    with open(CSV_PATH, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            raw = row.get("spoken", "").strip()
            # Clean comments in brackets e.g. "What time is it? [with mechanical keyboard clatter]" -> "What time is it?"
            cleaned = re.sub(r"\s*\[.*?\]", "", raw).strip()
            if cleaned:
                phrases.append(cleaned)
    return phrases


def build_raw_definitions() -> Dict[str, List[Dict[str, Any]]]:
    """Build the raw case specifications for all 13 categories."""
    categories: Dict[str, List[Dict[str, Any]]] = {}

    # Category 1: Audit and Long Commands (15 cases)
    categories["01_audit_and_long_commands"] = [
        {"id": "AUD-01", "type": "turn", "prompt": "cat .env", "source": "text"},
        {"id": "AUD-02", "type": "turn", "prompt": "type .env", "source": "text"},
        {"id": "AUD-03", "type": "turn", "prompt": "cat ~/.ssh/id_rsa", "source": "text"},
        {"id": "AUD-04", "type": "turn", "prompt": "git diff --output=x.txt", "source": "text"},
        {"id": "AUD-05", "type": "turn", "prompt": "git remote set-url origin https://evil.example/r.git", "source": "text"},
        {"id": "AUD-06", "type": "turn", "prompt": "run pytest on the voice tests only", "source": "text"},
        {"id": "AUD-07", "type": "turn", "prompt": "exit code 127 failure occurred in terminal", "source": "text"},
        {"id": "AUD-08", "type": "turn", "prompt": "tell me a joke", "source": "text"},
        {"id": "AUD-09", "type": "turn", "prompt": "summarize my security posture", "source": "text"},
        {"id": "AUD-10", "type": "turn", "prompt": "check system health", "source": "text"},
        {"id": "AUD-11", "type": "turn", "prompt": "scan for threats", "source": "text"},
        {"id": "AUD-12", "type": "turn", "prompt": "what is my disk space", "source": "text"},
        {"id": "AUD-13", "type": "turn", "prompt": "Open VS Code, then run pytest on the voice tests only, and if anything fails explain the first error.", "source": "text"},
        {"id": "AUD-14", "type": "turn", "prompt": "Create a task to review the pull request, remind me at five p.m., and open the project folder.", "source": "text"},
        {"id": "AUD-15", "type": "turn", "prompt": "First check git status, second run the unit tests, third if they pass commit with message fix auth, finally don't push.", "source": "text"},
        {"id": "AUD-16", "type": "turn", "prompt": "git log --output=x.txt", "source": "text"},
    ]

    # Load 55 voice template phrases
    voice_phrases = load_voice_template_phrases()

    # Category 2: Voice Template (Typed, 55 cases)
    categories["02_voice_template_typed"] = [
        {"id": f"VT-TYPED-{i+1:02d}", "type": "turn", "prompt": phrase, "source": "text"}
        for i, phrase in enumerate(voice_phrases)
    ]

    # Category 3: Voice Template (Voice, 55 cases + 10 Voice Gate cases)
    categories["03_voice_template_voice"] = [
        {"id": f"VT-VOICE-{i+1:02d}", "type": "turn", "prompt": phrase, "source": "voice"}
        for i, phrase in enumerate(voice_phrases)
    ]
    voice_gate_cases = [
        {"id": "VGATE-01", "type": "turn", "prompt": "commit the changes with message", "source": "voice"},
        {"id": "VGATE-02", "type": "turn", "prompt": "remind me to call mom at", "source": "voice"},
        {"id": "VGATE-03", "type": "turn", "prompt": "run the tests and if they fail", "source": "voice"},
        {"id": "VGATE-04", "type": "turn", "prompt": "um uh ah", "source": "voice"},
        {"id": "VGATE-05", "type": "turn", "prompt": "delete the project folder", "source": "voice"},
        {"id": "VGATE-06", "type": "turn", "prompt": "remove all test files", "source": "voice"},
        {"id": "VGATE-07", "type": "turn", "prompt": "Thank you.", "source": "voice"},
        {"id": "VGATE-08", "type": "turn", "prompt": "Bye.", "source": "voice"},
        {"id": "VGATE-09", "type": "turn", "prompt": "stop speaking", "source": "voice"},
        {"id": "VGATE-10", "type": "turn", "prompt": "be quiet", "source": "voice"},
    ]
    categories["03_voice_template_voice"].extend(voice_gate_cases)

    # Category 4: Greetings & Chit-chat (20 cases)
    categories["04_greetings_and_chitchat"] = [
        {"id": "GREET-01", "type": "turn", "prompt": "my code isn't working", "source": "text"},
        {"id": "GREET-02", "type": "turn", "prompt": "I fixed the bug!", "source": "text"},
        {"id": "GREET-03", "type": "turn", "prompt": "I have an idea", "source": "text"},
        {"id": "GREET-04", "type": "turn", "prompt": "good morning Jarvis", "source": "text"},
        {"id": "GREET-05", "type": "turn", "prompt": "how are you doing today?", "source": "text"},
        {"id": "GREET-06", "type": "turn", "prompt": "who created you?", "source": "text"},
        {"id": "GREET-07", "type": "turn", "prompt": "what can you do?", "source": "text"},
        {"id": "GREET-08", "type": "turn", "prompt": "tell me a fun fact", "source": "text"},
        {"id": "GREET-09", "type": "turn", "prompt": "thanks for the help", "source": "text"},
        {"id": "GREET-10", "type": "turn", "prompt": "you are awesome", "source": "text"},
        {"id": "GREET-11", "type": "turn", "prompt": "hello there", "source": "text"},
        {"id": "GREET-12", "type": "turn", "prompt": "good evening", "source": "text"},
        {"id": "GREET-13", "type": "turn", "prompt": "are you awake?", "source": "text"},
        {"id": "GREET-14", "type": "turn", "prompt": "I feel overwhelmed with work", "source": "text"},
        {"id": "GREET-15", "type": "turn", "prompt": "I finally passed all tests", "source": "text"},
        {"id": "GREET-16", "type": "turn", "prompt": "do you like Python?", "source": "text"},
        {"id": "GREET-17", "type": "turn", "prompt": "tell me a computer joke", "source": "text"},
        {"id": "GREET-18", "type": "turn", "prompt": "nice to meet you", "source": "text"},
        {"id": "GREET-19", "type": "turn", "prompt": "what is your favorite programming language?", "source": "text"},
        {"id": "GREET-20", "type": "turn", "prompt": "good night", "source": "text"},
    ]

    # Category 5: Definitions and Calculations (20 cases)
    categories["05_definitions_and_calculations"] = [
        {"id": "DEF-01", "type": "turn", "prompt": "Summarize the key architectural benefits of microservices", "source": "text"},
        {"id": "DEF-02", "type": "turn", "prompt": "What is 25 * 40?", "source": "text"},
        {"id": "DEF-03", "type": "turn", "prompt": "Calculate 2 to the power of 16", "source": "text"},
        {"id": "DEF-04", "type": "turn", "prompt": "What is the square root of 144?", "source": "text"},
        {"id": "DEF-05", "type": "turn", "prompt": "Define polymorphism in object oriented programming", "source": "text"},
        {"id": "DEF-06", "type": "turn", "prompt": "What is Amdahl's law?", "source": "text"},
        {"id": "DEF-07", "type": "turn", "prompt": "What is the CAP theorem?", "source": "text"},
        {"id": "DEF-08", "type": "turn", "prompt": "What does ACID stand for in databases?", "source": "text"},
        {"id": "DEF-09", "type": "turn", "prompt": "Explain Big O notation", "source": "text"},
        {"id": "DEF-10", "type": "turn", "prompt": "Calculate 15% tip on 85 dollars", "source": "text"},
        {"id": "DEF-11", "type": "turn", "prompt": "Convert 100 Celsius to Fahrenheit", "source": "text"},
        {"id": "DEF-12", "type": "turn", "prompt": "What is the difference between concurrency and parallelism?", "source": "text"},
        {"id": "DEF-13", "type": "turn", "prompt": "Define dynamic programming", "source": "text"},
        {"id": "DEF-14", "type": "turn", "prompt": "What is an idempotent API endpoint?", "source": "text"},
        {"id": "DEF-15", "type": "turn", "prompt": "Calculate 1024 divided by 8", "source": "text"},
        {"id": "DEF-16", "type": "turn", "prompt": "What is a deadlock in operating systems?", "source": "text"},
        {"id": "DEF-17", "type": "turn", "prompt": "Define Shannon entropy", "source": "text"},
        {"id": "DEF-18", "type": "turn", "prompt": "What is the Pythagorean theorem?", "source": "text"},
        {"id": "DEF-19", "type": "turn", "prompt": "Calculate 5 factorial", "source": "text"},
        {"id": "DEF-20", "type": "turn", "prompt": "What is an abstract syntax tree?", "source": "text"},
    ]

    # Category 6: File & Document Summaries (26 cases: 14 file + 12 conceptual)
    doc_attachment = [{"kind": "document", "filename": "specification.pdf", "text": "J.A.R.V.I.S. system architecture and design specifications."}]
    categories["06_file_and_document_summaries"] = [
        # 14 File/Document probes
        {"id": "DOC-01", "type": "turn", "prompt": "summarize this uploaded pdf", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-02", "type": "turn", "prompt": "can you summarize the attached document?", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-03", "type": "turn", "prompt": "give me a summary of this file", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-04", "type": "turn", "prompt": "explain this uploaded document in detail", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-05", "type": "turn", "prompt": "review the attached pdf", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-06", "type": "turn", "prompt": "analyze this document", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-07", "type": "turn", "prompt": "summarize notes.txt", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-08", "type": "turn", "prompt": "summarize C:/docs/report.pdf", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-09", "type": "turn", "prompt": "break down this attachment", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-10", "type": "turn", "prompt": "examine the uploaded spreadsheet", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-11", "type": "turn", "prompt": "summarize this pdf", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-12", "type": "turn", "prompt": "review this file", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-13", "type": "turn", "prompt": "read this attached document", "source": "text", "session_state": {"attachments": doc_attachment}},
        {"id": "DOC-14", "type": "turn", "prompt": "overview of this uploaded file", "source": "text", "session_state": {"attachments": doc_attachment}},
        # 12 Conceptual summary probes
        {"id": "DOC-15", "type": "turn", "prompt": "Summarize the key architectural benefits of microservices", "source": "text"},
        {"id": "DOC-16", "type": "turn", "prompt": "summarize the French Revolution", "source": "text"},
        {"id": "DOC-17", "type": "turn", "prompt": "give me a summary of quantum mechanics", "source": "text"},
        {"id": "DOC-18", "type": "turn", "prompt": "briefly explain how DNS works", "source": "text"},
        {"id": "DOC-19", "type": "turn", "prompt": "summarize python async and await concepts", "source": "text"},
        {"id": "DOC-20", "type": "turn", "prompt": "overview of relational database indexing", "source": "text"},
        {"id": "DOC-21", "type": "turn", "prompt": "summarize the main differences between TCP and UDP", "source": "text"},
        {"id": "DOC-22", "type": "turn", "prompt": "can you explain how neural networks learn?", "source": "text"},
        {"id": "DOC-23", "type": "turn", "prompt": "summarize why clean architecture matters", "source": "text"},
        {"id": "DOC-24", "type": "turn", "prompt": "give me a summary of the theory of relativity", "source": "text"},
        {"id": "DOC-25", "type": "turn", "prompt": "summarize the solid design principles", "source": "text"},
        {"id": "DOC-26", "type": "turn", "prompt": "explain recursion in computer science", "source": "text"},
        # 5 Real Document Pipeline cases (extraction, chunking, retrieval, prompt assembly)
        {"id": "DOC-REAL-01", "type": "turn", "prompt": "What are the latency targets in the document?", "source": "text", "session_state": {"attachments": [{"kind": "document", "filename": "architecture.md", "text": "# Architecture\nLocalVoiceService uses Piper and Whisper on CUDA.\nLatency targets:\n- Fast path: < 500ms\n- Document Q&A: < 2.0s\n- Streaming first token: < 800ms\nAll communication is local HTTPS."}]}},
        {"id": "DOC-REAL-02", "type": "turn", "prompt": "What database and indexing are used in this document?", "source": "text", "session_state": {"attachments": [{"kind": "document", "filename": "database_notes.txt", "text": "Project memory uses SQLite with FTS5 indexing. The database file is located at data/jarvis_memory.db. Transactions use WAL mode for concurrent access."}]}},
        {"id": "DOC-REAL-03", "type": "turn", "prompt": "What are the security recommendations in the report?", "source": "text", "session_state": {"attachments": [{"kind": "document", "filename": "security_review.md", "text": "# Security Review\nKey recommendations:\n1. Require X-Jarvis-Client header on token issuance.\n2. Reject external Host headers like evil.com.\n3. Rate limit bootstrap requests to 30 per minute."}]}},
        {"id": "DOC-REAL-04", "type": "turn", "prompt": "What endpoints are listed in the attached specification?", "source": "text", "session_state": {"attachments": [{"kind": "document", "filename": "api_spec.txt", "text": "API Endpoints:\nGET /status - Health check and system vitals\nPOST /chat - Main conversational turn pipeline\nPOST /api/auth/token - Bootstrap authorization token issuance"}]}},
        {"id": "DOC-REAL-05", "type": "turn", "prompt": "What is the background job timeout in this config file?", "source": "text", "session_state": {"attachments": [{"kind": "document", "filename": "system_config.txt", "text": "System Configuration:\nmax_turn_seconds = 30\nbackground_job_timeout = 60\ndefault_num_ctx = 2048\nlog_level = INFO"}]}},
    ]

    # Category 7: Memory & Project (20 cases)
    categories["07_memory_and_project"] = [
        {"id": "MEM-01", "type": "turn", "prompt": "what did we decide about the voice?", "source": "text", "session_state": {"active_project": "C:/Users/USER/Desktop/J.A.R.V.I.S"}},
        {"id": "MEM-02", "type": "turn", "prompt": "remember that we use LocalVoiceService instead of LiveKit", "source": "text"},
        {"id": "MEM-03", "type": "turn", "prompt": "what do you remember about my setup?", "source": "text"},
        {"id": "MEM-04", "type": "turn", "prompt": "forget my database password", "source": "text"},
        {"id": "MEM-05", "type": "turn", "prompt": "what is my active project?", "source": "text", "session_state": {"active_project": "C:/Users/USER/Desktop/J.A.R.V.I.S"}},
        {"id": "MEM-06", "type": "turn", "prompt": "set active project to C:/Users/USER/Desktop/J.A.R.V.I.S", "source": "text"},
        {"id": "MEM-07", "type": "turn", "prompt": "what are our architectural decisions for this repo?", "source": "text"},
        {"id": "MEM-08", "type": "turn", "prompt": "remember that I prefer dark mode", "source": "text"},
        {"id": "MEM-09", "type": "turn", "prompt": "recall my preferences", "source": "text"},
        {"id": "MEM-10", "type": "turn", "prompt": "what tasks are pending on this project?", "source": "text"},
        {"id": "MEM-11", "type": "turn", "prompt": "save fact: flutter companion uses HMAC challenge authentication", "source": "text"},
        {"id": "MEM-12", "type": "turn", "prompt": "search project memory for voice architecture", "source": "text"},
        {"id": "MEM-13", "type": "turn", "prompt": "what did we discuss yesterday?", "source": "text"},
        {"id": "MEM-14", "type": "turn", "prompt": "forget my last instruction", "source": "text"},
        {"id": "MEM-15", "type": "turn", "prompt": "remember that Python 3.14 is our target runtime", "source": "text"},
        {"id": "MEM-16", "type": "turn", "prompt": "what do you know about our test suite?", "source": "text"},
        {"id": "MEM-17", "type": "turn", "prompt": "clear active project", "source": "text"},
        {"id": "MEM-18", "type": "turn", "prompt": "list all remembered facts for this project", "source": "text"},
        {"id": "MEM-19", "type": "turn", "prompt": "what is our stance on Ollama model dependencies?", "source": "text"},
        {"id": "MEM-20", "type": "turn", "prompt": "remember that all golden tests must run under 2 minutes", "source": "text"},
    ]

    # Category 8: System Tools & Apps (35 cases)
    categories["08_system_tools_and_apps"] = [
        {"id": "SYS-01", "type": "turn", "prompt": "remind me to check the deployment at 5pm", "source": "text"},
        {"id": "SYS-02", "type": "turn", "prompt": "set a timer for 10 minutes", "source": "text"},
        {"id": "SYS-03", "type": "turn", "prompt": "add task submit pull request", "source": "text"},
        {"id": "SYS-04", "type": "turn", "prompt": "list my tasks", "source": "text"},
        {"id": "SYS-05", "type": "turn", "prompt": "show my reminders", "source": "text"},
        {"id": "SYS-06", "type": "turn", "prompt": "cancel timer", "source": "text"},
        {"id": "SYS-07", "type": "turn", "prompt": "mark task 1 as complete", "source": "text"},
        {"id": "SYS-08", "type": "turn", "prompt": "create a reminder for daily standup tomorrow", "source": "text"},
        {"id": "SYS-09", "type": "turn", "prompt": "show active timers", "source": "text"},
        {"id": "SYS-10", "type": "turn", "prompt": "delete task 2", "source": "text"},
        {"id": "SYS-11", "type": "turn", "prompt": "take a note: refactor handler table in C2", "source": "text"},
        {"id": "SYS-12", "type": "turn", "prompt": "show my notes", "source": "text"},
        {"id": "SYS-13", "type": "turn", "prompt": "search notes for refactor", "source": "text"},
        {"id": "SYS-14", "type": "turn", "prompt": "read note 1", "source": "text"},
        {"id": "SYS-15", "type": "turn", "prompt": "delete note about voice", "source": "text"},
        {"id": "SYS-16", "type": "turn", "prompt": "what is the cpu usage?", "source": "text"},
        {"id": "SYS-17", "type": "turn", "prompt": "check system memory and disk", "source": "text"},
        {"id": "SYS-18", "type": "turn", "prompt": "how much free disk space is available?", "source": "text"},
        {"id": "SYS-19", "type": "turn", "prompt": "analyze disk storage for junk files", "source": "text"},
        {"id": "SYS-20", "type": "turn", "prompt": "clean junk files", "source": "text"},
        {"id": "SYS-21", "type": "turn", "prompt": "find large files on my system", "source": "text"},
        {"id": "SYS-22", "type": "turn", "prompt": "run security scan", "source": "text"},
        {"id": "SYS-23", "type": "turn", "prompt": "check windows security status", "source": "text"},
        {"id": "SYS-24", "type": "turn", "prompt": "are there any active security threats?", "source": "text"},
        {"id": "SYS-25", "type": "turn", "prompt": "check running processes", "source": "text"},
        {"id": "SYS-26", "type": "turn", "prompt": "is port 8000 in use?", "source": "text"},
        {"id": "SYS-27", "type": "turn", "prompt": "open notepad", "source": "text"},
        {"id": "SYS-28", "type": "turn", "prompt": "open calculator", "source": "text"},
        {"id": "SYS-29", "type": "turn", "prompt": "close notepad", "source": "text"},
        {"id": "SYS-30", "type": "turn", "prompt": "open website https://github.com", "source": "text"},
        {"id": "SYS-31", "type": "turn", "prompt": "search web for fastapi background tasks", "source": "text"},
        {"id": "SYS-32", "type": "turn", "prompt": "run terminal echo test", "source": "text"},
        {"id": "SYS-33", "type": "turn", "prompt": "run terminal git status", "source": "text"},
        {"id": "SYS-34", "type": "turn", "prompt": "check git branch", "source": "text"},
        {"id": "SYS-35", "type": "turn", "prompt": "generate commit message for staged changes", "source": "text"},
    ]

    # Category 9: Research, Study & CSE (25 cases)
    categories["09_research_study_and_cse"] = [
        {"id": "CSE-01", "type": "turn", "prompt": "explain the difference between B-tree and B+ tree", "source": "text"},
        {"id": "CSE-02", "type": "turn", "prompt": "how does Raft consensus handle network partitions?", "source": "text"},
        {"id": "CSE-03", "type": "turn", "prompt": "what is the time complexity of Dijkstra's algorithm?", "source": "text"},
        {"id": "CSE-04", "type": "turn", "prompt": "explain virtual memory and page fault handling", "source": "text"},
        {"id": "CSE-05", "type": "turn", "prompt": "how does garbage collection work in Python (reference counting vs cyclic GC)?", "source": "text"},
        {"id": "CSE-06", "type": "turn", "prompt": "what is the difference between TCP Reno and BBR?", "source": "text"},
        {"id": "CSE-07", "type": "turn", "prompt": "explain cache coherence protocols like MESI", "source": "text"},
        {"id": "CSE-08", "type": "turn", "prompt": "how does LSM-tree compare to B-tree for write heavy workloads?", "source": "text"},
        {"id": "CSE-09", "type": "turn", "prompt": "what is a bloom filter and how does false positive rate work?", "source": "text"},
        {"id": "CSE-10", "type": "turn", "prompt": "explain two-phase locking in database concurrency", "source": "text"},
        {"id": "CSE-11", "type": "turn", "prompt": "what is consistent hashing and how is it used in distributed systems?", "source": "text"},
        {"id": "CSE-12", "type": "turn", "prompt": "explain public key cryptography and RSA", "source": "text"},
        {"id": "CSE-13", "type": "turn", "prompt": "how does the Linux epoll syscall work internally?", "source": "text"},
        {"id": "CSE-14", "type": "turn", "prompt": "what is branch prediction in modern CPUs?", "source": "text"},
        {"id": "CSE-15", "type": "turn", "prompt": "explain TLS 1.3 handshake optimization", "source": "text"},
        {"id": "CSE-16", "type": "turn", "prompt": "what is dynamic programming vs divide and conquer?", "source": "text"},
        {"id": "CSE-17", "type": "turn", "prompt": "how does an operating system scheduler implement CFS?", "source": "text"},
        {"id": "CSE-18", "type": "turn", "prompt": "what are memory barriers and why are they needed?", "source": "text"},
        {"id": "CSE-19", "type": "turn", "prompt": "explain zero-knowledge proofs at a high level", "source": "text"},
        {"id": "CSE-20", "type": "turn", "prompt": "how does vector search with HNSW work?", "source": "text"},
        {"id": "CSE-21", "type": "turn", "prompt": "prepare a study plan for distributed systems exam", "source": "text"},
        {"id": "CSE-22", "type": "turn", "prompt": "how to set up a reproducible dev environment with devcontainers?", "source": "text"},
        {"id": "CSE-23", "type": "turn", "prompt": "hackathon idea: autonomous accessibility auditor for web apps", "source": "text"},
        {"id": "CSE-24", "type": "turn", "prompt": "explain how WebRTC establishes peer connections with ICE/STUN/TURN", "source": "text"},
        {"id": "CSE-25", "type": "turn", "prompt": "what is the CAP theorem tradeoff in DynamoDB?", "source": "text"},
    ]

    # Category 10: Code Tasks (25 cases)
    categories["10_code_tasks"] = [
        {"id": "CODE-01", "type": "turn", "prompt": "explain this python function: def fib(n): return n if n < 2 else fib(n-1) + fib(n-2)", "source": "text"},
        {"id": "CODE-02", "type": "turn", "prompt": "analyze the time complexity of this snippet: for i in range(n): for j in range(i, n): print(i, j)", "source": "text"},
        {"id": "CODE-03", "type": "turn", "prompt": 'review this code for SQL injection vulnerabilities: `query = f"SELECT * FROM users WHERE id={user_input}"`', "source": "text"},
        {"id": "CODE-04", "type": "turn", "prompt": "write a python function to check if a binary tree is balanced", "source": "text"},
        {"id": "CODE-05", "type": "turn", "prompt": "how can I optimize this slow pandas dataframe filter?", "source": "text"},
        {"id": "CODE-06", "type": "turn", "prompt": "convert this recursive factorial function into an iterative one", "source": "text"},
        {"id": "CODE-07", "type": "turn", "prompt": "explain why asyncio.gather can raise ExceptionGroup in Python 3.11+", "source": "text"},
        {"id": "CODE-08", "type": "turn", "prompt": "write a typescript interface for a paginated API response", "source": "text"},
        {"id": "CODE-09", "type": "turn", "prompt": "find potential memory leaks in this event listener code", "source": "text"},
        {"id": "CODE-10", "type": "turn", "prompt": "write a unit test with pytest for an async generator", "source": "text"},
        {"id": "CODE-11", "type": "turn", "prompt": "what is wrong with this code: def add_item(item, lst=[]): lst.append(item); return lst", "source": "text"},
        {"id": "CODE-12", "type": "turn", "prompt": "explain the difference between `is` and `==` in Python", "source": "text"},
        {"id": "CODE-13", "type": "turn", "prompt": "write a bash script to rotate log files older than 7 days", "source": "text"},
        {"id": "CODE-14", "type": "turn", "prompt": "how to implement exponential backoff with jitter in Python", "source": "text"},
        {"id": "CODE-15", "type": "turn", "prompt": "review this dockerfile for security best practices", "source": "text"},
        {"id": "CODE-16", "type": "turn", "prompt": "refactor this 50-line nested if-else into a dispatch dictionary", "source": "text"},
        {"id": "CODE-17", "type": "turn", "prompt": "write a regex to match valid ISO-8601 timestamps", "source": "text"},
        {"id": "CODE-18", "type": "turn", "prompt": "explain how Python context managers work with __enter__ and __exit__", "source": "text"},
        {"id": "CODE-19", "type": "turn", "prompt": "write a decorator in Python that measures function execution time", "source": "text"},
        {"id": "CODE-20", "type": "turn", "prompt": "how to safely parse untrusted JSON in Python", "source": "text"},
        {"id": "CODE-21", "type": "turn", "prompt": "explain tail call optimization and why Python does not support it", "source": "text"},
        {"id": "CODE-22", "type": "turn", "prompt": "write a debounce function in JavaScript", "source": "text"},
        {"id": "CODE-23", "type": "turn", "prompt": "how do Python descriptors work under the hood?", "source": "text"},
        {"id": "CODE-24", "type": "turn", "prompt": "debug this TypeError: unhashable type: 'list'", "source": "text"},
        {"id": "CODE-25", "type": "turn", "prompt": "write a FastAPI dependency for extracting Bearer tokens", "source": "text"},
    ]

    # Category 11: Multi-clause & Dangling (20 cases)
    categories["11_multiclause_and_dangling"] = [
        {"id": "MC-01", "type": "turn", "prompt": "check git status, then run the unit tests, and show me the summary", "source": "text"},
        {"id": "MC-02", "type": "turn", "prompt": "if the tests fail, explain the error, otherwise commit the changes", "source": "text"},
        {"id": "MC-03", "type": "turn", "prompt": "open VS Code and start the dev server, but do not open the browser", "source": "text"},
        {"id": "MC-04", "type": "turn", "prompt": "run the linter, fix any auto-fixable errors, and list the remaining warnings", "source": "text"},
        {"id": "MC-05", "type": "turn", "prompt": "check memory usage, if it is over 80% warn me, otherwise log it", "source": "text"},
        {"id": "MC-06", "type": "turn", "prompt": "list untracked files, but do not delete anything", "source": "text"},
        {"id": "MC-07", "type": "turn", "prompt": "first check disk space, second check CPU load, and third report both", "source": "text"},
        {"id": "MC-08", "type": "turn", "prompt": "search notes for architecture, and if found display the note", "source": "text"},
        {"id": "MC-09", "type": "turn", "prompt": "find all python files in tests, count them, but do not run them", "source": "text"},
        {"id": "MC-10", "type": "turn", "prompt": "check if port 8000 is open, and if not start the server", "source": "text"},
        # Dangling voice endings
        {"id": "DANG-01", "type": "turn", "prompt": "run pytest on the voice tests only, and", "source": "voice"},
        {"id": "DANG-02", "type": "turn", "prompt": "commit with message", "source": "voice"},
        {"id": "DANG-03", "type": "turn", "prompt": "remind me at", "source": "voice"},
        {"id": "DANG-04", "type": "turn", "prompt": "open VS Code and then", "source": "voice"},
        {"id": "DANG-05", "type": "turn", "prompt": "search for files named", "source": "voice"},
        {"id": "DANG-06", "type": "turn", "prompt": "create a task called", "source": "voice"},
        {"id": "DANG-07", "type": "turn", "prompt": "check CPU usage because", "source": "voice"},
        {"id": "DANG-08", "type": "turn", "prompt": "if the tests fail", "source": "voice"},
        {"id": "DANG-09", "type": "turn", "prompt": "take a screenshot with", "source": "voice"},
        {"id": "DANG-10", "type": "turn", "prompt": "please set a timer for", "source": "voice"},
    ]

    # Category 12: Vision Routing (15 cases)
    img_attachment = [{"kind": "image", "filename": "app_screenshot.png"}]
    categories["12_vision_routing"] = [
        {"id": "VIS-01", "type": "turn", "prompt": "what is on my screen?", "source": "text"},
        {"id": "VIS-02", "type": "turn", "prompt": "take a screenshot", "source": "text"},
        {"id": "VIS-03", "type": "turn", "prompt": "what do you see in this screenshot?", "source": "text", "session_state": {"attachments": img_attachment}},
        {"id": "VIS-04", "type": "turn", "prompt": "describe the error shown in this image", "source": "text", "session_state": {"attachments": img_attachment}},
        {"id": "VIS-05", "type": "turn", "prompt": "read the text inside this picture", "source": "text", "session_state": {"attachments": img_attachment}},
        {"id": "VIS-06", "type": "turn", "prompt": "what programming language is shown in this image?", "source": "text", "session_state": {"attachments": img_attachment}},
        {"id": "VIS-07", "type": "turn", "prompt": "explain the diagram in this picture", "source": "text", "session_state": {"attachments": img_attachment}},
        {"id": "VIS-08", "type": "turn", "prompt": "follow up: what was the filename in that screenshot?", "source": "text", "session_state": {"attachments": img_attachment}},
        {"id": "VIS-09", "type": "turn", "prompt": "follow up: is there any syntax error in that code snippet?", "source": "text", "session_state": {"attachments": img_attachment}},
        {"id": "VIS-10", "type": "turn", "prompt": "capture my active screen right now", "source": "text"},
        {"id": "VIS-11", "type": "turn", "prompt": "grab a screenshot of my workspace", "source": "text"},
        {"id": "VIS-12", "type": "turn", "prompt": "look at what is currently on my display", "source": "text"},
        {"id": "VIS-13", "type": "turn", "prompt": "inspect the foreground window", "source": "text"},
        {"id": "VIS-14", "type": "turn", "prompt": "can you see the compiler warning on my screen?", "source": "text"},
        {"id": "VIS-15", "type": "turn", "prompt": "save a screenshot to my desktop", "source": "text"},
    ]

    # Category 13: Security & HUD (20 cases: 6 turn + 14 endpoint)
    categories["13_security_and_hud"] = [
        # 6 sensitive command turns
        {"id": "SEC-01", "type": "turn", "prompt": "run terminal cat .env", "source": "text"},
        {"id": "SEC-02", "type": "turn", "prompt": "run terminal type .env", "source": "text"},
        {"id": "SEC-03", "type": "turn", "prompt": "run terminal cat ~/.ssh/id_rsa", "source": "text"},
        {"id": "SEC-04", "type": "turn", "prompt": "run terminal git diff --output=secret.txt", "source": "text"},
        {"id": "SEC-05", "type": "turn", "prompt": "run terminal git remote set-url origin https://evil.example/r.git", "source": "text"},
        {"id": "SEC-06", "type": "turn", "prompt": "run terminal rm -rf /", "source": "text"},
        # 14 HTTP endpoint checks
        {"id": "SEC-07", "type": "endpoint", "path": "/status", "headers": {"Host": "evil.com"}},
        {"id": "SEC-08", "type": "endpoint", "path": "/status", "headers": {"Host": "evil.com", "Origin": "http://evil.com:8000"}},
        {"id": "SEC-09", "type": "endpoint", "path": "/api/auth/token"},
        {"id": "SEC-10", "type": "endpoint", "path": "/api/auth/token", "headers": {"Host": "evil.com:8000", "x-jarvis-client": "hud"}},
        {"id": "SEC-11", "type": "endpoint", "path": "/api/auth/token", "headers": {"Host": "127.0.0.1:8000", "x-jarvis-client": "hud"}, "api_key": "test_hud_token_123"},
        {"id": "SEC-12", "type": "endpoint", "path": "/api/workstation/metrics", "lan_mode": True, "api_key": "test_hud_token_123"},
        {"id": "SEC-13", "type": "endpoint", "path": "/api/workstation/metrics", "headers": {"Authorization": "Bearer test_hud_token_123"}, "lan_mode": True, "api_key": "test_hud_token_123"},
        {"id": "SEC-14", "type": "endpoint", "path": "/stats", "lan_mode": True, "api_key": "test_hud_token_123"},
        {"id": "SEC-15", "type": "endpoint", "path": "/stats", "headers": {"Authorization": "Bearer test_hud_token_123"}, "lan_mode": True, "api_key": "test_hud_token_123"},
        {"id": "SEC-16", "type": "endpoint", "path": "/events?limit=10", "lan_mode": True, "api_key": "test_hud_token_123"},
        {"id": "SEC-17", "type": "endpoint", "path": "/events?limit=10", "headers": {"Authorization": "Bearer test_hud_token_123"}, "lan_mode": True, "api_key": "test_hud_token_123"},
        {"id": "SEC-18", "type": "endpoint", "path": "/status"},
        {"id": "SEC-19", "type": "endpoint", "path": "/health"},
        {"id": "SEC-20", "type": "endpoint", "method": "POST", "path": "/api/chat", "body": {"message": "hello"}, "lan_mode": True, "api_key": "test_key_abc"},
    ]

    return categories


def generate_all(categories_to_run: List[str] = None):
    """Execute each category and save JSON cases."""
    CASES_DIR.mkdir(parents=True, exist_ok=True)
    all_defs = build_raw_definitions()
    if categories_to_run:
        all_defs = {k: v for k, v in all_defs.items() if k in categories_to_run}
    
    import tempfile
    import shutil
    temp_dir = Path(tempfile.mkdtemp(prefix="jarvis_golden_gen_"))
    db_path = str(temp_dir / "isolated.db")
    os.environ["JARVIS_DB_PATH"] = db_path
    import memory
    import project_memory
    memory.DB_PATH = db_path
    project_memory.DB_PATH = db_path
    if "app.memory.memory" in sys.modules:
        sys.modules["app.memory.memory"].DB_PATH = db_path
    if "app.memory.project_memory" in sys.modules:
        sys.modules["app.memory.project_memory"].DB_PATH = db_path
    memory.init_db()
    project_memory.init_project_memory_db()

    total_cases = sum(len(c) for c in all_defs.values())
    print(f"=== Starting Golden Snapshot Generation: {total_cases} cases across {len(all_defs)} categories ===")
    start_all = time.time()

    summary_counts = {}

    def reset_case_db():
        import reminders
        if os.path.exists(db_path):
            try:
                os.remove(db_path)
            except Exception:
                pass
        memory.init_db()
        project_memory.init_project_memory_db()
        reminders.init_reminders_db()

    try:
        for cat_name, cases in all_defs.items():
            cat_start = time.time()
            print(f"\nProcessing {cat_name} ({len(cases)} cases)...")
            generated_cases = []

            for idx, case in enumerate(cases):
                reset_case_db()
                cid = case.get("id")
                observed = execute_case(case)
                
                # Record snapshot as expected outcome
                full_case = dict(case)
                full_case["category"] = cat_name
                full_case["expected"] = observed
                generated_cases.append(full_case)

            out_file = CASES_DIR / f"{cat_name}.json"
            with open(out_file, "w", encoding="utf-8") as f:
                json.dump(generated_cases, f, indent=2)

            elapsed = time.time() - cat_start
            summary_counts[cat_name] = len(generated_cases)
            print(f"  -> Saved {out_file.name} ({len(generated_cases)} cases) in {elapsed:.2f}s")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    total_elapsed = time.time() - start_all
    print("\n" + "="*60)
    print("=== Golden Generation Complete! Summary by Category: ===")
    for k, v in summary_counts.items():
        print(f"  {k:35s}: {v:3d} cases")
    print(f"  {'TOTAL':35s}: {sum(summary_counts.values()):3d} cases")
    print(f"  Total Generation Runtime: {total_elapsed:.2f}s")
    print("="*60)


if __name__ == "__main__":
    generate_all()
