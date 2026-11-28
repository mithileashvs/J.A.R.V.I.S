"""
tests/unit/test_phase47_generation_reserve.py - Tests for generation reserve policy.

Verifies:
1. 1200 tokens reserved only for long-answer requests:
   - Code generation
   - Research
   - Explicit 'explain in detail', 'in-depth', 'step by step', etc.
2. Noun substrings like 'plan' or 'project' do NOT reserve 1200 tokens (stay at default 300).
3. 10 phrasings tested for each category.
"""

import pytest
from app.conversation.intent_router import Intent, classify
from app.pipeline import should_reserve_long_generation

LONG_ANSWER_PHRASINGS = [
    ("write a python function to reverse a linked list", Intent.CODE_GENERATION),
    ("research modern database consensus algorithms", Intent.RESEARCH),
    ("explain in detail how virtual memory and paging work", None),
    ("give me an in-depth explanation of the Raft consensus protocol", None),
    ("elaborate thoroughly on microservice failure isolation", None),
    ("walk me through the implementation of a binary search tree", None),
    ("step by step guide to configuring nginx reverse proxy", None),
    ("deep dive into Linux epoll internals", None),
    ("write code to compute shortest path in a graph", Intent.CODE_GENERATION),
    ("implement a rate limiter using token bucket algorithm", Intent.CODE_GENERATION),
]

SHORT_ANSWER_PHRASINGS = [
    "what is the plan for tomorrow?",
    "what is my active project?",
    "tell me about the project roadmap",
    "who is managing this project?",
    "how do I run tests for this project?",
    "do you have any ideas?",
    "show project notes",
    "what time is it?",
    "what is virtual memory?",
    "what is the timeline for completion?",
]


@pytest.mark.parametrize("query,routed", LONG_ANSWER_PHRASINGS)
def test_long_answer_queries_reserve_1200(query, routed):
    """Long-answer queries must trigger the 1200 token reservation."""
    res = should_reserve_long_generation(query, routed_intent=routed)
    assert res is True, f"Query '{query}' expected to reserve 1200 tokens, got False"


@pytest.mark.parametrize("query", SHORT_ANSWER_PHRASINGS)
def test_short_and_keyword_queries_do_not_reserve_1200(query):
    """Queries containing substrings like 'plan' or 'project' must NOT reserve 1200 tokens."""
    res = should_reserve_long_generation(query)
    assert res is False, f"Query '{query}' should NOT reserve 1200 tokens, got True"
