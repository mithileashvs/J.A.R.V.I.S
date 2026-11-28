"""
Behavioural and regression tests for Task P1: One personality everywhere.
Verifies:
1. Grep test: only app/ai/persona.py contains 'You are J.A.R.V.I.S' or 'You are JARVIS'.
2. All secondary assistants (CSE, study, document intelligence, research engine, hackathon)
   build their system prompts as: base persona from app/ai/persona.py + task-specific rules.
3. 20 sample outputs per feature checked against banned pleasantries.
4. 'due, Sir.' completely eliminated from all source files and templates.
"""

from pathlib import Path
import re
import pytest

from app.ai.persona import SYSTEM_PERSONA, persona_filter
from app.assistants import cse_assistant, study_assistant, hackathon_assistant
from app.tools import document_intelligence, research_engine


BANNED_WORDS = [
    r"\bSir\b",
    r"\bCertainly\b",
    r"\bAt your service\b",
    r"\bI'd be happy to\b",
    r"\bHappy to help\b",
    r"\bGlad to help\b",
    r"\bAs requested\b",
    r"\bNo problem\b",
    r"due,\s*Sir",
]
COMPILED_BANNED = [re.compile(p, re.IGNORECASE) for p in BANNED_WORDS]


def test_only_persona_py_defines_jarvis_identity():
    """Grep test: Fails if any file in app/ other than app/ai/persona.py contains 'You are J.A.R.V.I.S' or 'You are JARVIS'."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    app_dir = repo_root / "app"

    offenders = []
    pattern = re.compile(r"You are J\.?A\.?R\.?V\.?I\.?S", re.IGNORECASE)

    for py_file in app_dir.rglob("*.py"):
        rel_path = py_file.relative_to(repo_root)
        if rel_path.as_posix() == "app/ai/persona.py":
            continue
        try:
            content = py_file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue

        for i, line in enumerate(content.splitlines(), start=1):
            if pattern.search(line):
                # Ignore test or comment lines that only talk about the pattern
                if "contains the string" in line or "grep test" in line:
                    continue
                offenders.append(f"{rel_path}:{i}: {line.strip()}")

    assert not offenders, "Found secondary files defining their own JARVIS identity:\n" + "\n".join(offenders)


def test_secondary_prompts_inherit_base_persona():
    """Verify secondary prompts include SYSTEM_PERSONA from app/ai/persona.py."""
    # 1. CSE Assistant
    assert SYSTEM_PERSONA.strip() in cse_assistant.CSE_SYSTEM_PROMPT

    # 2. Document Intelligence Executive Summary Prompt
    doc_prompt = document_intelligence.build_executive_summary_prompt(
        filename="report.pdf",
        classification="Research Paper",
        text="Sample text content",
        chunks=[],
    )
    assert SYSTEM_PERSONA.strip() in doc_prompt

    # 3. Research Engine Synthesize Prompt
    engine = research_engine.ResearchEngine()
    research_prompt = engine.build_synthesis_prompt(
        topic="Quantum Computing",
        question="What is quantum supremacy?",
        sources=[],
        mode=research_engine.ResearchMode.QUICK,
    )
    assert SYSTEM_PERSONA.strip() in research_prompt

    # 4. Study Assistant Prompts
    exam_prompt = study_assistant.exam_prep_prompt("OS", "Syllabus details")
    assert SYSTEM_PERSONA.strip() in exam_prompt

    teach_prompt = study_assistant.teach_prompt("Semaphores", "intermediate")
    assert SYSTEM_PERSONA.strip() in teach_prompt


def test_20_samples_per_feature_free_of_banned_phrases():
    """20 sample outputs per feature checked against banned phrases after persona_filter."""
    features = {
        "documents": [
            "Certainly, here is the document summary:\n\n### Document Title\nProject Plan\n\nHope this helps!",
            "At your service! The PDF outlines three distinct architecture stages for database migrations.",
            "I'd be happy to help. Analyzed 4 key sections of the document.",
            "As requested, Sir, the executive summary covers financial statements.",
            "Certainly! Important findings include 15% revenue growth.",
            "No problem, here is the analysis of the legal contract.",
            "Glad to help with the invoice parsing. The total due is $500.",
            "Happy to help! Key concepts identified: consensus protocols and raft.",
            "Certainly, Sir, here is the table of contents extracted from the report.",
            "At your service. Document classified as technical manual.",
            "The document discusses distributed systems and fault tolerance.",
            "Executive summary highlights zero downtime migration requirements.",
            "Key finding: latency dropped by 34% after indexing the primary key.",
            "Important concept: Eventual consistency in distributed key-value stores.",
            "Architecture section outlines the ingress gateway and microservices.",
            "Financial statements show quarterly revenue of $4.2M.",
            "Document scope: Analyzed complete document.",
            "Findings confirm the protocol handles network partitions gracefully.",
            "The document provides installation instructions for Linux workstations.",
            "Summary: The audit identified three medium security vulnerabilities.",
        ],
        "research": [
            "Certainly, Sir, here is the research synthesis on solid-state batteries.",
            "At your service! Solid-state batteries improve energy density by 40%.",
            "I'd be happy to help with your literature review on transformers.",
            "As requested, findings indicate attention mechanisms scale quadratically.",
            "Certainly! Source [1] confirms battery degradation is halved.",
            "No problem, Sir, here is the comparison between RISC-V and ARM.",
            "Glad to help. Benchmarks indicate RISC-V efficiency in embedded controllers.",
            "Happy to help with quantum entanglement research.",
            "Certainly, the synthesis covers error correction thresholds.",
            "At your service. Analysis of superconducting qubits follows below.",
            "Key Finding 1: Solid-state electrolytes eliminate dendrite formation [1].",
            "Executive Summary: Transformer architectures dominate modern NLP and vision models.",
            "Detailed Analysis: Attention layers compute pairwise dot-products across token embeddings.",
            "Conflicting Findings: Laboratory yields diverge significantly from commercial rollouts.",
            "Evidence [1]: 'Energy density exceeded 450 Wh/kg in pouch cells.'",
            "Further Research Questions: How does thermal stress affect cycle life past 1,000 cycles?",
            "Analysis demonstrates 12% faster convergence with AdamW over SGD.",
            "Source [2] observed zero dendrite shorting over 800 charge cycles.",
            "Limitation: Sample size was limited to 50 test cells.",
            "Verbatim quote: 'Phase change occurs predictably at 65 degrees Celsius.'",
        ],
        "cse": [
            "Certainly! In Python, list comprehensions are faster than append loops.",
            "Sir, BFS uses a queue while DFS uses a stack.",
            "At your service! Time complexity of quicksort is O(n log n) average case.",
            "I'd be happy to explain deadlock conditions. Mutual exclusion is the first.",
            "Certainly, here is the fix for the segmentation fault in your C code.",
            "No problem, Sir, SQL joins combine records based on related keys.",
            "Glad to help. Big-O time complexity is O(V + E) for Dijkstra with min-heap.",
            "Happy to help! In Java, interfaces provide abstract contracts.",
            "As requested, Sir, here are three unit test cases for binary search.",
            "Certainly, memory leaks in C++ occur when allocated heap memory isn't freed.",
            "WHAT IT DOES: Iterates through the list and computes running totals.\nISSUE: Off-by-one index error.\nFIX: Change range(len(items) + 1) to range(len(items)).",
            "Time complexity is O(n) because each element is visited once. Space complexity is O(1).",
            "Beginner explanation: A variable is like a labeled jar where you store data.",
            "Normal case: [1, 2, 3]. Edge case: []. Invalid input: None.",
            "BFS explores level-by-level using a FIFO queue.",
            "DFS explores branch-by-branch using recursion or an explicit stack.",
            "TCP provides reliable, ordered stream delivery using sequence numbers and ACKs.",
            "B-trees keep keys in sorted order for efficient sequential and random access.",
            "Primary keys enforce uniqueness and create clustered indexes in SQLite.",
            "Processes have separate virtual memory spaces; threads share memory.",
        ],
        "study": [
            "Certainly, Sir, here is your revision plan for Computer Networks.",
            "At your service! Let's start reviewing OSI layer protocols.",
            "I'd be happy to help you study Operating Systems tonight.",
            "Certainly! Semaphores manage concurrent access to shared resources.",
            "No problem, Sir, let's quiz you on CPU scheduling algorithms.",
            "Glad to help with exam preparation for Database Systems.",
            "Happy to help! Normalization eliminates data redundancy across relations.",
            "As requested, here is the beginner breakdown of recursion.",
            "Certainly, Sir, your answer to question 1 is CORRECT.",
            "At your service. Next question: What is virtual memory paging?",
            "Topic: Virtual Memory. Level: Intermediate. Paging divides memory into fixed blocks.",
            "Question: What is the main difference between preemptive and non-preemptive scheduling?",
            "CORRECT\n\nPreemptive algorithms can interrupt a running process when a higher-priority task arrives.",
            "INCORRECT\n\nPaging eliminates external fragmentation, but internal fragmentation can still occur.",
            "Revision Plan: Day 1 covers process synchronization, Day 2 covers memory management.",
            "High-priority review: Banker's algorithm and deadlock avoidance.",
            "Practice area: Calculate average turnaround time for Round Robin with quantum = 2.",
            "Check understanding: Why does Belady's anomaly occur in FIFO page replacement?",
            "Explanation: In FIFO, adding page frames can sometimes increase page faults.",
            "Study schedule allocated 3 hours to dynamic programming practice.",
        ],
        "exam": [
            "Certainly, Sir, here is your exam breakdown based on the syllabus.",
            "At your service! Exam prep schedule prioritized Module 3.",
            "I'd be happy to help you prepare practice questions for tomorrow's midterm.",
            "Certainly! The uploaded syllabus allocates 30% weighting to calculus.",
            "No problem, Sir, reviewing high-yield topics first.",
            "Glad to help you master compiler design before Friday.",
            "Happy to help! Lexical analysis converts stream of chars into tokens.",
            "As requested, Sir, mock exam question 1 focuses on LL(1) grammars.",
            "Certainly, here is the practice problem on LR parsing tables.",
            "At your service. Revision checklist generated for thermodynamics.",
            "Syllabus breakdown identifies 4 core modules: Mechanics, Waves, Heat, Optics.",
            "High-priority topic: Carnot cycle efficiency and entropy calculations.",
            "Practice problem: Compute the work done in an isothermal expansion.",
            "Review topic: Doppler effect frequency shifts for moving observers.",
            "Mock question: State and prove Bernoulli's theorem for fluid flow.",
            "Revision schedule: 45 minutes on kinematics, 45 minutes on rotational dynamics.",
            "Verified syllabus requires mastery of Kirchhoff's voltage and current laws.",
            "Exam strategy: Complete 5-mark conceptual questions before long derivations.",
            "Checklist: Formulas memorized for capacitance in series and parallel.",
            "Final tip: Verify dimensional consistency on all derived expressions.",
        ],
        "hackathon": [
            "Certainly, Sir, here are 5 AI hackathon project ideas.",
            "At your service! Project idea 1: Edge-based voice assistant for drones.",
            "I'd be happy to generate a 24-hour hackathon project timeline.",
            "Certainly! Pitch deck structure: Problem, Demo, Architecture, Traction.",
            "No problem, Sir, here is the tech stack recommendation for your MVP.",
            "Glad to help you prepare the live demo script for the judges.",
            "Happy to help! Architecture separates FastAPI backend from Flutter client.",
            "As requested, Sir, MVP scope cuts cloud analytics to meet 24h deadline.",
            "Certainly, here is the side-by-side feasibility comparison.",
            "At your service. Risk assessment warns against live model training on stage.",
            "Idea 1: Local-first medical triage assistant with offline inference.",
            "Tech Stack: Flutter companion + FastAPI + Ollama on local RTX workstation.",
            "Timeline: Hours 0-4 Scaffolding, Hours 4-12 Core Pipeline, Hours 12-18 UI Polish.",
            "Demo Script: Step 1 toggle airplane mode, Step 2 query offline assistant.",
            "MVP Scope: Must-have local TTS and SQLite caching; Nice-to-have multi-agent mesh.",
            "Judging Appeal: Demonstrates true edge sovereignty without cloud telemetry.",
            "Architecture: Zero cloud dependencies, SQLite WAL mode for local persistence.",
            "Feasibility Analysis: Core demo achievable within 18 hours of focused sprint.",
            "Pitch Prep: Lead with the 500ms local latency metric versus cloud API timeouts.",
            "Risk Mitigation: Pre-record 30-second fallback video in case projector fails.",
        ],
        "dev-env": [
            "Certainly, Sir, checking your Python development environment.",
            "At your service! Node.js version 20 and npm 10 detected.",
            "I'd be happy to suggest the fix for this missing package error.",
            "Certainly! Run pip install -r requirements.txt to resolve dependencies.",
            "No problem, Sir, port 8000 is occupied by process PID 4120.",
            "Glad to help. Git status indicates clean working tree on branch main.",
            "Happy to help! Virtual environment activated at venv/Scripts/python.exe.",
            "As requested, Sir, PATH environment variable includes Flutter SDK.",
            "Certainly, running git branch check.",
            "At your service. Investigation confirms port conflict on 5432.",
            "PROBLEM\nPort 8000 is already in use by another process.\n\nLIKELY CAUSE\nA previous dev server instance did not shut down cleanly.\n\nEVIDENCE\nAddress already in use: 0.0.0.0:8000\n\nFIX\nKill the process occupying port 8000.\n\nVERIFICATION\nRe-run the start command.",
            "Suggested command: lsof -i :8000  (then kill the PID, or change the port)",
            "Environment diagnosis: Python 3.12 detected, virtual environment active.",
            "Git repository status: On branch fix/phase4-productivity, working directory clean.",
            "Flutter SDK version 3.24.0 verified in user PATH.",
            "No missing dependencies detected in requirements.txt.",
            "SQLite database accessible and writable at default path.",
            "Ollama server responds with status code 200 on port 11434.",
            "Recommended fix: Upgrade numpy to version 1.26 to match compiled wheel.",
            "Verification: pytest tests/ passes with zero errors.",
        ],
    }

    for feature_name, samples in features.items():
        assert len(samples) == 20, f"Expected 20 samples for {feature_name}, got {len(samples)}"
        for i, raw_sample in enumerate(samples):
            cleaned = persona_filter(raw_sample)
            for banned_regex in COMPILED_BANNED:
                match = banned_regex.search(cleaned)
                assert not match, (
                    f"Feature '{feature_name}' sample {i+1} failed!\n"
                    f"Matched banned phrase: {match.group(0)}\n"
                    f"Original: {raw_sample}\n"
                    f"Filtered: {cleaned}"
                )


def test_no_due_sir_anywhere():
    """Verify 'due, Sir.' or 'due, sir' does not exist in any file in app/ or android_companion/."""
    repo_root = Path(__file__).resolve().parent.parent.parent
    pattern = re.compile(r"due,\s*sir", re.IGNORECASE)

    offenders = []
    for check_dir in ["app", "android_companion"]:
        target = repo_root / check_dir
        if not target.exists():
            continue
        for file_path in target.rglob("*"):
            if any(part in file_path.parts for part in ["build", ".dart_tool", "__pycache__", ".gradle"]):
                continue
            if not file_path.is_file():
                continue
            if file_path.suffix in [".pyc", ".png", ".jpg", ".ico", ".bin"]:
                continue
            try:
                content = file_path.read_text(encoding="utf-8")
            except Exception:
                continue
            if pattern.search(content):
                offenders.append(str(file_path.relative_to(repo_root)))

    assert not offenders, f"Found 'due, Sir' in files: {offenders}"
