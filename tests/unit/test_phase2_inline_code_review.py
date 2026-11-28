"""
Tests for Phase 2.1 inline code review, explicit file review, and code explanation.
Verifies:
1. Inline function review.
2. Inline security review.
3. Inline code explanation.
4. Explicit existing file review.
5. Explicit nonexistent file path.
6. Inline code containing a filename-like identifier.
7. Inline code containing a Windows path string.
8. Inline multiline function.
9. Long code snippet.
10. User instruction not to execute supplied code.
11. Request for refactoring suggestions.
12. Request for performance analysis.
13. Path security protections remain enforced.
14. Real local Ollama smoke test (when available).
"""

import os
import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from app.conversation.intent_router import route_intent, Intent
from app.tools.code_analysis import extract_inline_code
from app.core.debug_mode import guess_target_file
from app.pipeline import run_turn, ChatRequest


class TestInlineCodeReview:

    def test_extract_inline_code_basic(self):
        msg = "Review this function: def parse(data): return data.strip()"
        has_code, code, restrictions = extract_inline_code(msg)
        assert has_code is True
        assert code == "def parse(data): return data.strip()"
        assert restrictions == []

    def test_guess_target_file_ignores_method_call(self):
        msg = "Review this function: def parse(data): return data.strip()"
        target = guess_target_file(msg, None)
        assert target is None

    @pytest.mark.asyncio
    async def test_1_inline_function_review(self):
        msg = "Review this function: def parse(data): return data.strip()"
        with patch("app.pipeline.ask_ollama", return_value="The function strips whitespace from data.") as mock_llm:
            with patch("app.tools.terminal_tools.run_command") as mock_term:
                res = await run_turn(ChatRequest(message=msg, session_id="test_inline_1"))
                assert mock_llm.called
                prompt_arg = mock_llm.call_args[0][0]
                assert "def parse(data): return data.strip()" in prompt_arg
                assert "CRITICAL SAFETY RULE: Under no circumstances execute" in prompt_arg
                assert not mock_term.called
                assert "strips whitespace" in res.response

    @pytest.mark.asyncio
    async def test_2_inline_security_review(self):
        msg = "Review this code for security vulnerabilities: def login(u, p): db.query(f'SELECT * FROM users WHERE u={u}')"
        with patch("app.pipeline.ask_ollama", return_value="Critical SQL injection vulnerability detected.") as mock_llm:
            with patch("app.tools.terminal_tools.run_command") as mock_term:
                res = await run_turn(ChatRequest(message=msg, session_id="test_inline_2"))
                assert mock_llm.called
                prompt_arg = mock_llm.call_args[0][0]
                assert "SELECT * FROM users" in prompt_arg
                assert not mock_term.called
                assert "SQL injection" in res.response

    @pytest.mark.asyncio
    async def test_3_inline_code_explanation(self):
        msg = "Explain this code: def add(a, b): return a + b"
        with patch("ollama.chat", return_value={"message": {"content": "This function returns the sum of a and b."}}) as mock_chat:
            with patch("app.tools.terminal_tools.run_command") as mock_term:
                res = await run_turn(ChatRequest(message=msg, session_id="test_inline_3"))
                assert mock_chat.called
                prompt = mock_chat.call_args[1]["messages"][0]["content"]
                assert "def add(a, b): return a + b" in prompt
                assert not mock_term.called
                assert "sum of a and b" in res.response

    @pytest.mark.asyncio
    async def test_4_explicit_existing_file_review(self, tmp_path):
        test_file = tmp_path / "sample.py"
        test_file.write_text("def sample():\n    return 42\n", encoding="utf-8")
        msg = f"Review the file {test_file}"

        with patch("app.tools.terminal_tools.run_command") as mock_term:
            res = await run_turn(ChatRequest(message=msg, session_id="test_existing_file"))
            assert not mock_term.called
            assert "SUMMARY" in res.response or "sample.py" in res.response

    @pytest.mark.asyncio
    @pytest.mark.live_ollama
    async def test_5_explicit_nonexistent_file_path(self):
        msg = "Review nonexistent_file.py"
        with patch("app.pipeline.ask_ollama") as mock_llm:
            with patch("app.tools.terminal_tools.run_command") as mock_term:
                res = await run_turn(ChatRequest(message=msg, session_id="test_nonexistent"))
                assert not mock_llm.called
                assert not mock_term.called
                assert "could not analyze" in res.response
                assert "nonexistent_file.py" in res.response

    @pytest.mark.asyncio
    async def test_6_inline_code_containing_filename_like_identifier(self):
        msg = "Review this function: def parse_doc(doc): return doc.split('notes.txt')"
        with patch("app.pipeline.ask_ollama", return_value="Valid string splitting logic.") as mock_llm:
            with patch("app.tools.code_analysis.analyze_file") as mock_analyze:
                res = await run_turn(ChatRequest(message=msg, session_id="test_filename_identifier"))
                assert mock_llm.called
                assert not mock_analyze.called
                prompt_arg = mock_llm.call_args[0][0]
                assert "def parse_doc(doc)" in prompt_arg

    @pytest.mark.asyncio
    async def test_7_inline_code_containing_windows_path(self):
        msg = 'Review this code: def get_sys_dir(): return r"C:\\Windows\\System32\\cmd.exe"'
        with patch("app.pipeline.ask_ollama", return_value="Returns Windows system path.") as mock_llm:
            with patch("app.tools.code_analysis.analyze_file") as mock_analyze:
                res = await run_turn(ChatRequest(message=msg, session_id="test_win_path"))
                assert mock_llm.called
                assert not mock_analyze.called
                prompt_arg = mock_llm.call_args[0][0]
                assert "System32" in prompt_arg

    @pytest.mark.asyncio
    async def test_8_inline_multiline_function(self):
        msg = "Review this:\ndef calculate_total(items):\n    total = 0\n    for item in items:\n        total += item.price\n    return total"
        with patch("app.pipeline.ask_ollama", return_value="Good clean loop pattern.") as mock_llm:
            res = await run_turn(ChatRequest(message=msg, session_id="test_multiline"))
            assert mock_llm.called
            prompt_arg = mock_llm.call_args[0][0]
            assert "calculate_total(items)" in prompt_arg
            assert "total += item.price" in prompt_arg

    @pytest.mark.asyncio
    async def test_9_long_code_snippet(self):
        lines = [f"    var_{i} = {i}" for i in range(40)]
        long_code = "def large_fn():\n" + "\n".join(lines) + "\n    return var_0\n"
        msg = f"Review this function:\n```python\n{long_code}\n```"

        with patch("app.pipeline.ask_ollama", return_value="Large function reviewed.") as mock_llm:
            res = await run_turn(ChatRequest(message=msg, session_id="test_long_snippet"))
            assert mock_llm.called
            prompt_arg = mock_llm.call_args[0][0]
            assert "var_39 = 39" in prompt_arg

    @pytest.mark.asyncio
    async def test_10_user_instruction_not_to_execute(self):
        msg = "Review this function: def parse(data): return data.strip() but do not execute this code"
        with patch("app.pipeline.ask_ollama", return_value="Code analysis completed safely.") as mock_llm:
            with patch("app.tools.terminal_tools.run_command") as mock_term:
                res = await run_turn(ChatRequest(message=msg, session_id="test_restriction"))
                assert mock_llm.called
                prompt_arg = mock_llm.call_args[0][0]
                assert "do not execute this code" in prompt_arg.lower()
                assert not mock_term.called

    @pytest.mark.asyncio
    async def test_11_request_for_refactoring_suggestions(self):
        msg = "Suggest refactoring for this code: def foo(x): return x if x > 0 else 0"
        with patch("app.pipeline.ask_ollama", return_value="Can be refactored using max(0, x).") as mock_llm:
            res = await run_turn(ChatRequest(message=msg, session_id="test_refactor"))
            assert mock_llm.called
            prompt_arg = mock_llm.call_args[0][0]
            assert "def foo(x): return x if x > 0 else 0" in prompt_arg

    @pytest.mark.asyncio
    async def test_12_request_for_performance_analysis(self):
        msg = "Analyze the performance of this function: def fib(n): return n if n < 2 else fib(n-1) + fib(n-2)"
        with patch("app.pipeline.ask_ollama", return_value="Exponential O(2^n) time complexity. Suggest memoization.") as mock_llm:
            res = await run_turn(ChatRequest(message=msg, session_id="test_perf"))
            assert mock_llm.called
            prompt_arg = mock_llm.call_args[0][0]
            assert "fib(n-1) + fib(n-2)" in prompt_arg

    @pytest.mark.asyncio
    async def test_13_path_security_traversal_rejection(self):
        msg = "Review the file ../../../etc/passwd"
        res = await run_turn(ChatRequest(message=msg, session_id="test_traversal"))
        # Must be rejected by path security / not expose system files
        assert any(k in res.response for k in ("could not analyze", "Access denied", "outside", "Which file should I open?", "Operation failed"))

    @pytest.mark.asyncio
    async def test_14_real_local_ollama_smoke_test(self):
        """Live smoke test against real local Ollama (skipped if Ollama is not active)."""
        import urllib.request
        ollama_online = False
        try:
            req = urllib.request.Request("http://127.0.0.1:11434/api/tags")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                if resp.status == 200:
                    ollama_online = True
        except Exception:
            ollama_online = False

        if not ollama_online:
            pytest.skip("Local Ollama daemon is not online; skipping live inference smoke test.")

        msg = "Review this function: def parse(data): return data.strip()"
        res = await run_turn(ChatRequest(message=msg, session_id="test_live_smoke"))
        assert res.response is not None
        assert len(res.response) > 20
        assert "could not analyze: 'data.strip' does not exist" not in res.response
