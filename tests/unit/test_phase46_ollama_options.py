"""
tests/unit/test_phase46_ollama_options.py - Phase 4.6 regression tests for unified Ollama options.

Verifies:
(a) AST/source invariant: every Ollama call in app/ routes options through get_ollama_options,
    never passes keep_alive inside options, and passes keep_alive top-level.
(b) Sequential mocked product calls (chat then classifier) pass identical runner options,
    keep_alive top-level only, and think=False.
(c) Startup _warm_ollama passes exact same options as real chat defaults and identical runner options.
"""

import ast
import pathlib
from unittest.mock import patch

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
APP_DIR = REPO_ROOT / "app"

LOCKED_RUNNER_KEYS = frozenset({
    "num_ctx",
    "num_batch",
    "num_gpu",
    "num_thread",
    "use_mmap",
    "use_mlock",
    "low_vram",
    "main_gpu",
    "num_keep",
    "f16_kv",
    "vocab_only",
    "numa",
    "rope_frequency_base",
    "rope_frequency_scale",
    "flash_attention",
    "kv_cache_type",
})


def _kwarg_map(call: ast.Call) -> dict[str, ast.AST]:
    return {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}


def _collect_shared_option_vars(fn_node: ast.AST) -> set[str]:
    """Collect variable names in a function scope assigned directly from get_ollama_options(...)."""
    vars_from_shared: set[str] = set()
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            fn = node.value.func
            if isinstance(fn, ast.Name) and fn.id == "get_ollama_options":
                for tgt in node.targets:
                    if isinstance(tgt, ast.Name):
                        vars_from_shared.add(tgt.id)
    return vars_from_shared


def _is_get_ollama_options_call(node: ast.AST, shared_vars: set[str]) -> bool:
    if isinstance(node, ast.Call):
        fn = node.func
        return isinstance(fn, ast.Name) and fn.id == "get_ollama_options"
    if isinstance(node, ast.Name):
        return node.id in shared_vars
    return False


def _dict_contains_forbidden_keys(dict_node: ast.Dict) -> list[str]:
    bad: list[str] = []
    for k in dict_node.keys:
        if isinstance(k, ast.Constant) and isinstance(k.value, str):
            if k.value == "keep_alive" or k.value in LOCKED_RUNNER_KEYS:
                bad.append(k.value)
    return bad


def test_ast_all_app_ollama_calls_use_shared_options():
    """
    (a) AST/source invariant across app/:
    - Every ollama.chat, ollama.generate, client.chat, client.generate, and _chat_call
      (outside _chat_call's forwarding body itself) must supply options via get_ollama_options(...)
      and top-level keep_alive.
    - No inline dict passed to options or get_ollama_options may include keep_alive or locked runner keys.
    - No direct HTTP calls in app/ may hit /api/chat or /api/generate bypassing the shared layer.
    - Any openai.LLM configured against Ollama (/v1) in app/ must configure num_ctx & keep_alive
      from get_ollama_options/DEFAULT_KEEP_ALIVE.
    """
    violations: list[str] = []

    for py_file in sorted(APP_DIR.rglob("*.py")):
        rel = py_file.relative_to(REPO_ROOT).as_posix()
        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=rel)

        # Build parent links so we know enclosing FunctionDef
        parent_fn: dict[ast.AST, ast.FunctionDef | ast.AsyncFunctionDef | None] = {}

        def _visit(node: ast.AST, cur_fn):
            parent_fn[node] = cur_fn
            next_fn = node if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else cur_fn
            for child in ast.iter_child_nodes(node):
                _visit(child, next_fn)

        _visit(tree, None)

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue

            enclosing = parent_fn.get(node)
            shared_vars = _collect_shared_option_vars(enclosing) if enclosing else set()
            kw = _kwarg_map(node)

            # Check get_ollama_options(...) calls themselves don't pass keep_alive or locked runner keys
            if isinstance(node.func, ast.Name) and node.func.id == "get_ollama_options":
                for arg in list(node.args) + [kw[k] for k in kw if k == "overrides"]:
                    if isinstance(arg, ast.Dict):
                        bad = _dict_contains_forbidden_keys(arg)
                        if bad:
                            violations.append(
                                f"{rel}:{node.lineno}: get_ollama_options() passed forbidden override key(s): {bad}"
                            )
                continue

            # Detect Ollama SDK / wrapper calls (direct OR via asyncio.to_thread / loop.run_in_executor)
            is_chat_call_wrapper = isinstance(node.func, ast.Name) and node.func.id == "_chat_call"
            is_ollama_method = (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in ("chat", "generate")
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in ("ollama", "client", "stream_client", "warmup_client")
            )
            is_to_thread_ollama = (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "to_thread"
                and node.args
                and (
                    (
                        isinstance(node.args[0], ast.Attribute)
                        and node.args[0].attr in ("chat", "generate")
                        and isinstance(node.args[0].value, ast.Name)
                        and node.args[0].value.id in ("ollama", "client", "stream_client", "warmup_client")
                    )
                    or (isinstance(node.args[0], ast.Name) and node.args[0].id == "_chat_call")
                )
            )

            if is_chat_call_wrapper or is_ollama_method or is_to_thread_ollama:
                # Allow forwarding inside def _chat_call(...)
                if enclosing and enclosing.name == "_chat_call":
                    continue

                if "options" not in kw:
                    violations.append(
                        f"{rel}:{node.lineno}: Ollama call missing `options=get_ollama_options(...)`"
                    )
                else:
                    opt_expr = kw["options"]
                    if isinstance(opt_expr, ast.Dict):
                        violations.append(
                            f"{rel}:{node.lineno}: Ollama call passes raw dict instead of `get_ollama_options(...)`"
                        )
                    elif not _is_get_ollama_options_call(opt_expr, shared_vars):
                        violations.append(
                            f"{rel}:{node.lineno}: Ollama `options` does not come directly from `get_ollama_options(...)`"
                        )

                if "keep_alive" not in kw:
                    violations.append(
                        f"{rel}:{node.lineno}: Ollama call missing top-level `keep_alive=...`"
                    )
                elif isinstance(kw["keep_alive"], ast.Constant) and kw["keep_alive"].value not in ("2m",):
                    violations.append(
                        f"{rel}:{node.lineno}: Ollama call hardcodes `keep_alive={kw['keep_alive'].value!r}` instead of DEFAULT_KEEP_ALIVE"
                    )

            # Detect openai.LLM pointed at Ollama in app/
            is_openai_llm = (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "LLM"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "openai"
            )
            if is_openai_llm and "base_url" in kw:
                extra_body = kw.get("extra_body")
                if not isinstance(extra_body, ast.Dict):
                    violations.append(
                        f"{rel}:{node.lineno}: openai.LLM targeting Ollama must set extra_body dict with num_ctx and keep_alive"
                    )
                else:
                    keys = {
                        k.value for k in extra_body.keys
                        if isinstance(k, ast.Constant) and isinstance(k.value, str)
                    }
                    if "num_ctx" not in keys or "keep_alive" not in keys:
                        violations.append(
                            f"{rel}:{node.lineno}: openai.LLM extra_body must include 'num_ctx' and 'keep_alive'"
                        )

            # Detect raw HTTP requests to Ollama generation endpoints
            for arg in list(node.args) + list(kw.values()):
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    if "/api/chat" in arg.value or "/api/generate" in arg.value:
                        violations.append(
                            f"{rel}:{node.lineno}: Raw HTTP call to Ollama endpoint {arg.value!r} bypasses shared client/options"
                        )

    assert not violations, "Ollama options AST audit failures:\n" + "\n".join(violations)


def test_shared_options_contract_all_purposes():
    """Verify get_ollama_options(purpose) enforces identical runner options and omits keep_alive."""
    from app.ai import ollama_options

    purposes = ("chat", "warm_up", "classifier", "vision", "code", "document", "research", "study", "voice")
    opts_by_purpose = {p: ollama_options.get_ollama_options(p) for p in purposes}

    baseline_ctx = opts_by_purpose["chat"]["num_ctx"]
    assert baseline_ctx == ollama_options.DEFAULT_NUM_CTX == 2048

    for p, opts in opts_by_purpose.items():
        assert "keep_alive" not in opts, f"keep_alive must NOT appear inside options for purpose={p}"
        assert opts["num_ctx"] == baseline_ctx, f"num_ctx mismatch for purpose={p}: {opts}"

    assert opts_by_purpose["warm_up"]["num_predict"] == 5
    assert opts_by_purpose["warm_up"]["temperature"] == opts_by_purpose["chat"]["temperature"]

    # Runner keys & keep_alive inside overrides must be rejected cleanly
    with pytest.raises(ValueError):
        ollama_options.get_ollama_options("chat", {"num_ctx": 4096})

    with pytest.raises(ValueError):
        ollama_options.get_ollama_options("chat", {"keep_alive": "10m"})


def test_consecutive_product_calls_chat_then_classifier_identical_runner_options():
    """
    (b) Sequential product test: real chat call followed by real classifier call
    must send identical runner options, keep_alive top-level only, and think=False.
    """
    from app.pipeline import ask_ollama
    from app.conversation.intent_router import classify
    from app.ai.ollama_options import DEFAULT_KEEP_ALIVE, DEFAULT_NUM_CTX

    captured_calls: list[dict] = []

    def fake_ollama_chat(**kwargs):
        captured_calls.append(kwargs)
        if kwargs.get("format") == "json":
            return {"message": {"content": '{"intent": "GENERAL_CHAT", "confidence": 0.95}'}}
        return {"message": {"content": "Clean architecture separates domain logic from delivery mechanisms."}}

    with patch("ollama.chat", side_effect=fake_ollama_chat):
        chat_reply = ask_ollama("Explain clean architecture in one sentence.")
        clf_result = classify("Analyze architectural trade-offs between eventual consistency and linearizability carefully.")

    assert "Clean architecture" in str(chat_reply)
    assert clf_result is not None
    assert len(captured_calls) == 2

    chat_call, clf_call = captured_calls[0], captured_calls[1]
    chat_opts = chat_call["options"]
    clf_opts = clf_call["options"]

    assert "keep_alive" not in chat_opts
    assert "keep_alive" not in clf_opts
    assert chat_call.get("keep_alive") == DEFAULT_KEEP_ALIVE
    assert clf_call.get("keep_alive") == DEFAULT_KEEP_ALIVE
    assert chat_call.get("think") is False
    assert clf_call.get("think") is False

    chat_runner = {k: v for k, v in chat_opts.items() if k in LOCKED_RUNNER_KEYS}
    clf_runner = {k: v for k, v in clf_opts.items() if k in LOCKED_RUNNER_KEYS}
    assert chat_runner == clf_runner == {"num_ctx": DEFAULT_NUM_CTX}


@pytest.mark.asyncio
async def test_warmup_options_equal_chat_options():
    """
    (c) Startup _warm_ollama options and top-level parameters must equal chat defaults
    and use identical runner options to live chat calls.
    """
    import app.main as main_mod
    from app.pipeline import ask_ollama
    from app.ai.ollama_options import get_ollama_options, DEFAULT_KEEP_ALIVE, DEFAULT_NUM_CTX

    assert hasattr(main_mod, "_warm_ollama"), "app.main must expose _warm_ollama helper for startup & verification"

    captured_calls: list[dict] = []

    def fake_ollama_chat(**kwargs):
        captured_calls.append(kwargs)
        return {"message": {"content": "Pong!"}}

    with patch("ollama.chat", side_effect=fake_ollama_chat):
        await main_mod._warm_ollama()
        ask_ollama("Hello JARVIS")

    assert len(captured_calls) == 2
    warmup_call, chat_call = captured_calls[0], captured_calls[1]

    expected_warmup = get_ollama_options("warm_up")
    assert warmup_call["options"] == expected_warmup
    assert warmup_call["options"]["num_predict"] == 5
    assert warmup_call["options"]["temperature"] == chat_call["options"]["temperature"]
    assert "keep_alive" not in warmup_call["options"]
    assert warmup_call.get("keep_alive") == chat_call.get("keep_alive") == DEFAULT_KEEP_ALIVE
    assert warmup_call.get("think") is False
    assert chat_call.get("think") is False
    assert warmup_call.get("model") == chat_call.get("model")

    warmup_runner = {k: v for k, v in warmup_call["options"].items() if k in LOCKED_RUNNER_KEYS}
    chat_runner = {k: v for k, v in chat_call["options"].items() if k in LOCKED_RUNNER_KEYS}
    assert warmup_runner == chat_runner == {"num_ctx": DEFAULT_NUM_CTX}


def test_ask_ollama_vision_matches_client_timeout_no_retry_and_options():
    """
    Phase 4.6 Step 0a: ask_ollama_vision uses get_ollama_client(60.0) matching the
    legacy httpx.Timeout(timeout=60.0, connect=5.0), issues exactly one request
    (zero retries), and passes unified vision options + top-level keep_alive.
    """
    import httpx
    import app.pipeline as pipeline_mod
    from app.ai.ollama_options import get_ollama_client, get_ollama_options, DEFAULT_KEEP_ALIVE

    vision_client = get_ollama_client(60.0)
    assert vision_client._client.timeout == httpx.Timeout(timeout=60.0, connect=5.0)
    assert getattr(vision_client._client._transport._pool, "_retries", 0) == 0

    calls = []

    def fake_chat(**kwargs):
        calls.append(kwargs)
        return {"message": {"content": "A clear test desktop window."}}

    with patch("app.pipeline.VISION_MODEL", "qwen3.5:4b"), \
         patch("ollama.chat", side_effect=fake_chat):
        reply = pipeline_mod.ask_ollama_vision("What is on screen?", ["ZmFrZQ=="])

    assert reply == "A clear test desktop window."
    assert len(calls) == 1
    assert calls[0]["options"] == get_ollama_options("vision") == {
        "num_ctx": 2048,
        "temperature": 0.6,
        "num_predict": 900,
    }
    assert calls[0]["keep_alive"] == DEFAULT_KEEP_ALIVE
    assert calls[0]["think"] is False
