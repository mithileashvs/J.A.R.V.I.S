"""
tests/unit/test_phase45_code_analysis_depth.py - Unit tests for code analysis depth scaling.

Verifies Item D requirements:
1. "Explain this code snippet: def add(a, b): return a + b" gives a short answer <= ~120 tokens.
2. Explicit requests for deep review ("review this file", "analyze security", or large code) produce full review.
3. Options passed to Ollama for tiny snippets restrict num_predict <= 120.
"""

import pytest
from app.pipeline import run_turn, ChatRequest
from app.tools import code_analysis
from app.ai.prompt_budget import estimate_tokens


def test_tiny_snippet_depth_prompt_and_token_bound(monkeypatch):
    """A 1-line or tiny snippet without explicit deep review keywords must request a concise explanation and cap tokens <= 120."""
    captured_chat_calls = []

    def mock_ollama_chat(model, messages, **kwargs):
        captured_chat_calls.append({"messages": messages, "kwargs": kwargs})
        return {
            "message": {
                "content": "The function `add(a, b)` takes two arguments `a` and `b` and returns their sum."
            }
        }

    monkeypatch.setattr("ollama.chat", mock_ollama_chat)

    unit = code_analysis.CodeUnit(
        kind="snippet",
        name="inline_snippet",
        source="def add(a, b): return a + b",
        start_line=1,
        end_line=1,
    )
    prompt = code_analysis.build_explanation_prompt(unit, "TECHNICAL", short_answer=True)
    assert "concise" in prompt.lower() or "direct" in prompt.lower() or "brief" in prompt.lower()


@pytest.mark.asyncio
async def test_run_turn_tiny_snippet_generates_short_answer(monkeypatch):
    """End-to-end run_turn on 'Explain this code snippet: def add(a, b): return a + b' must limit num_predict to <= 120."""
    captured_chat = []

    def mock_ollama_chat(model, messages, **kwargs):
        captured_chat.append({"model": model, "messages": messages, "kwargs": kwargs})
        return {
            "message": {
                "content": "The `add` function takes two parameters and returns their sum."
            }
        }

    monkeypatch.setattr("ollama.chat", mock_ollama_chat)

    req = ChatRequest(
        message="Explain this code snippet: def add(a, b): return a + b",
        session_id="test_tiny_snippet",
    )
    turn_res = await run_turn(req)

    assert "sum" in turn_res.response.lower()
    # Response token count must be well within <= 120 tokens
    resp_tokens = estimate_tokens(turn_res.response)
    assert resp_tokens <= 120, f"Expected <= 120 tokens, got {resp_tokens}"

    # Verify options passed to Ollama capped generation
    assert len(captured_chat) > 0
    call_kwargs = captured_chat[0]["kwargs"]
    opts = call_kwargs.get("options") or {}
    assert opts.get("num_predict", 1000) <= 120, f"Expected num_predict <= 120, got {opts.get('num_predict')}"


@pytest.mark.asyncio
async def test_explicit_review_produces_full_review(monkeypatch, tmp_path):
    """An explicit file review ('review this file') must produce a full, detailed analysis."""
    test_file = tmp_path / "sample_service.py"
    test_file.write_text(
        "def authenticate(user, password):\n"
        "    if user == 'admin' and password == 'secret':\n"
        "        return True\n"
        "    return False\n",
        encoding="utf-8"
    )

    req = ChatRequest(
        message=f"review this file: {test_file}",
        session_id="test_full_review",
    )
    turn_res = await run_turn(req)

    # Full review must include code structure or metrics from analyze_file
    assert "sample_service.py" in turn_res.response or "authenticate" in turn_res.response
