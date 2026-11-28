"""
tests/unit/test_phase46_benchmark_options.py - Phase 4.6 regression tests for scripts/run_phase4_benchmarks.py.

Verifies:
1. get_real_prompt_eval_count uses get_ollama_options("benchmark_eval") with uniform
   num_ctx=2048, top-level keep_alive=DEFAULT_KEEP_ALIVE, and think=False.
2. run_scenario_iteration never invokes get_real_prompt_eval_count (or extra ollama.chat
   eval calls) inside timed benchmark runs (especially Scenario 0 cold start & Scenario 11 swap).
3. Post-run prompt token evaluation helper populates summary & raw_runs prompt_tokens_est
   outside the timed scenario loop.
"""

from unittest.mock import patch

import pytest


def test_benchmark_prompt_eval_uses_shared_options_and_top_level_keep_alive():
    import scripts.run_phase4_benchmarks as bench
    from app.ai.ollama_options import DEFAULT_KEEP_ALIVE, DEFAULT_NUM_CTX, get_ollama_options

    bench.get_real_prompt_eval_count.cache_clear()
    captured = {}

    def fake_chat(**kwargs):
        captured.update(kwargs)
        return {"prompt_eval_count": 321}

    with patch("ollama.chat", side_effect=fake_chat):
        count = bench.get_real_prompt_eval_count("Hello JARVIS", model="qwen3.5:4b", extra_tokens=10)

    assert count == 331
    assert captured, "Expected get_real_prompt_eval_count to call Ollama chat"
    opts = captured.get("options") or {}
    assert opts == get_ollama_options("benchmark_eval")
    assert opts["num_ctx"] == DEFAULT_NUM_CTX == 2048
    assert opts["num_predict"] == 1
    assert "keep_alive" not in opts
    assert captured.get("keep_alive") == DEFAULT_KEEP_ALIVE
    assert captured.get("think") is False


@pytest.mark.asyncio
async def test_run_scenario_iteration_does_not_call_prompt_eval_inside_timed_region(monkeypatch):
    import scripts.run_phase4_benchmarks as bench

    async def fake_execute_turn(req, use_http=False, base_url="http://127.0.0.1:8000", token_sink=None):
        if token_sink:
            await token_sink("Mock ")
        return "Mock response text", {"execution_path": "FAST"}, 1.0, ["Mock", "response", "text"]

    def forbid_prompt_eval(*args, **kwargs):
        raise AssertionError("get_real_prompt_eval_count must NOT be called inside timed run_scenario_iteration")

    def forbid_ollama_chat(*args, **kwargs):
        raise AssertionError("ollama.chat must NOT be called for prompt counting inside timed run_scenario_iteration")

    monkeypatch.setattr(bench, "execute_turn", fake_execute_turn)
    monkeypatch.setattr(bench, "get_real_prompt_eval_count", forbid_prompt_eval)
    monkeypatch.setattr(bench, "get_gpu_memory_mib", lambda: {"used_mib": 1500.0, "total_mib": 6144.0})
    monkeypatch.setattr(bench, "get_real_screenshot_b64", lambda: "ZmFrZV9pbWFnZQ==")
    monkeypatch.setattr("ollama.chat", forbid_ollama_chat)

    for s_idx in (0, 1, 4, 8, 11):
        rec = await bench.run_scenario_iteration(
            scenario_idx=s_idx,
            session_id=f"test-bench-s{s_idx}",
        )
        assert rec["wall_ms"] >= 0.0
        assert rec["prompt_tokens_est"] > 0


def test_populate_scenario_prompt_tokens_runs_outside_timed_loop():
    import scripts.run_phase4_benchmarks as bench
    from app.ai.ollama_options import DEFAULT_KEEP_ALIVE, DEFAULT_NUM_CTX

    bench.get_real_prompt_eval_count.cache_clear()
    seen_calls = []

    def fake_chat(**kwargs):
        seen_calls.append(kwargs)
        return {"prompt_eval_count": 410}

    results = {
        "scenarios": {
            "Cold Start": {
                "scenario_index": 0,
                "prompt_tokens_est": {"median": 0, "max": 0},
                "raw_runs": [{"prompt_tokens_est": 0, "prompt_text": "Status check system initialization"}],
            },
            "Vision Question": {
                "scenario_index": 7,
                "prompt_tokens_est": {"median": 0, "max": 0},
                "raw_runs": [{"prompt_tokens_est": 0, "prompt_text": "What do you see in this uploaded image?", "extra_prompt_tokens": 512}],
            },
        }
    }

    with patch("ollama.chat", side_effect=fake_chat):
        bench.populate_scenario_prompt_tokens(results)

    assert len(seen_calls) == 2
    for call in seen_calls:
        assert call["options"]["num_ctx"] == DEFAULT_NUM_CTX
        assert "keep_alive" not in call["options"]
        assert call.get("keep_alive") == DEFAULT_KEEP_ALIVE
        assert call.get("think") is False

    assert results["scenarios"]["Cold Start"]["prompt_tokens_est"] == {"median": 410, "max": 410}
    assert results["scenarios"]["Vision Question"]["prompt_tokens_est"] == {"median": 922, "max": 922}
    assert results["scenarios"]["Vision Question"]["raw_runs"][0]["prompt_tokens_est"] == 922
