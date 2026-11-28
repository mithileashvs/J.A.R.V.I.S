"""
Unit tests for inverted question routing and deterministic execution path fastpath.
Guarantees zero LLM calls for questions, arithmetic, greetings, and host metric checks.
"""

import pytest
from app.conversation.intent_router import classify, Intent
from app.pipeline import determine_execution_path, ExecutionPath


@pytest.fixture(autouse=True)
def forbid_ollama_chat(monkeypatch):
    """
    Strict safety check: Any call to ollama.chat during these tests must fail.
    All tested probes MUST resolve deterministically.
    """
    def _explode(*args, **kwargs):
        raise AssertionError("ollama.chat was unexpectedly called! Deterministic fast path failed.")
    monkeypatch.setattr("ollama.chat", _explode)


# 20+ Pure questions: CS theory, math, greetings, definitions
PURE_QUESTION_PROBES = [
    "what is python?",
    "what is virtual memory?",
    "what is a process in an operating system?",
    "explain recursion",
    "define polymorphism",
    "describe a binary search tree",
    "what does a compiler do?",
    "why is memory management important?",
    "how does a cpu cache work?",
    "how do operating systems handle deadlocks?",
    "difference between processes and threads",
    "compare tcp and udp",
    "tell me about sorting algorithms",
    "can you explain how garbage collection works?",
    "who is alan turing?",
    "where is silicon valley?",
    "what is 25 * 4?",
    "calculate 128 / 8",
    "15 + 27",
    "2 to the power of 8",
    "25 x 4",
    "100 ÷ 5",
    "hi",
    "good morning",
    "what time is it?",
]


@pytest.mark.parametrize("query", PURE_QUESTION_PROBES)
def test_pure_questions_fastpath(query):
    result = classify(query)
    assert result.intent == Intent.GENERAL_CHAT, f"Failed for {query}: got {result.intent}"
    assert result.requires_tools is False


# 10 Concept vs Host Metric probes
CONCEPT_VS_HOST_PROBES = [
    # Concepts -> GENERAL_CHAT
    ("what is virtual memory?", Intent.GENERAL_CHAT),
    ("how does a cpu work?", Intent.GENERAL_CHAT),
    ("explain disk caching", Intent.GENERAL_CHAT),
    ("what is a gpu shader?", Intent.GENERAL_CHAT),
    ("what is memory management?", Intent.GENERAL_CHAT),
    # Host Metrics -> SYSTEM_MONITOR
    ("what is my memory usage?", Intent.SYSTEM_MONITOR),
    ("how much ram is free?", Intent.SYSTEM_MONITOR),
    ("what is my cpu usage?", Intent.SYSTEM_MONITOR),
    ("how much free disk space is available?", Intent.SYSTEM_MONITOR),
    ("is my battery low?", Intent.SYSTEM_MONITOR),
]


@pytest.mark.parametrize("query,expected_intent", CONCEPT_VS_HOST_PROBES)
def test_concept_vs_system_monitor(query, expected_intent):
    result = classify(query)
    assert result.intent == expected_intent, f"Query '{query}' expected {expected_intent}, got {result.intent}"
    if expected_intent == Intent.SYSTEM_MONITOR:
        assert result.requires_tools is True
    else:
        assert result.requires_tools is False


# 10 Action probes
ACTION_PROBES = [
    ("open notepad", Intent.APP_LAUNCH),
    ("launch vs code", Intent.APP_LAUNCH),
    ("close chrome", Intent.APP_CLOSE),
    ("quit notepad", Intent.APP_CLOSE),
    ("git status", Intent.GIT),
    ("git diff", Intent.GIT),
    ("remind me to submit assignment", Intent.REMINDER),
    ("set a reminder for dentist", Intent.REMINDER),
    ("summarize this uploaded pdf", Intent.FILE_OPERATION),
    ("write a python function to reverse a linked list", Intent.CODE_GENERATION),
]


@pytest.mark.parametrize("query,expected_intent", ACTION_PROBES)
def test_action_probes(query, expected_intent):
    result = classify(query)
    assert result.intent == expected_intent, f"Query '{query}' expected {expected_intent}, got {result.intent}"


def test_determine_execution_path_document_session():
    # Innocent questions in document session remain FAST
    assert determine_execution_path("what time is it?", has_attachments=True) == ExecutionPath.FAST
    assert determine_execution_path("what is 25 * 4?", has_attachments=True) == ExecutionPath.FAST
    assert determine_execution_path("what is python?", has_attachments=True) == ExecutionPath.FAST

    # Queries referencing document force STANDARD
    assert determine_execution_path("summarize the document", has_attachments=True) == ExecutionPath.STANDARD
    assert determine_execution_path("what does this file say about revenue?", has_attachments=True) == ExecutionPath.STANDARD
    assert determine_execution_path("explain the attached pdf", has_attachments=True) == ExecutionPath.STANDARD
