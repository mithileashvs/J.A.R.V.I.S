"""
tests/golden/harness.py - Execution harness and mock environment for golden characterization tests.

Provides deterministic execution for pipeline turns and security checks:
- LLM and external tools are mocked with deterministic outcomes.
- Output text is normalized to remove non-deterministic timestamps and UUIDs.
- Zero network, GPU, or Ollama server calls.
"""

import asyncio
import json
import re
import os
import sys
import uuid
from typing import Dict, Any, Optional, List
from unittest.mock import patch, MagicMock

from app.pipeline import run_turn, ChatRequest, _session_attachments, _remember_attachment
from app.conversation.intent_router import Intent, classify as classify_intent
from app.pipeline import ExecutionPath
from app.tools.tool_registry import tool_registry
from app.conversation.context_manager import context_manager
from app.ai.llm_orchestrator import set_chat_caller, set_list_caller
from app.automation.reminders import LOCAL_TZ
from datetime import datetime



def normalize_text(text: Optional[str]) -> str:
    """Normalize dynamic values (timestamps, dates, UUIDs, paths) to ensure determinism."""
    if not text:
        return ""
    # Normalize Windows backslashes in paths
    t = text.replace("\\\\", "/").replace("\\", "/")
    # Replace dynamic timestamps (e.g. 09:15 PM, 9:15 AM)
    t = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM|am|pm)\b", "<TIME>", t)
    # Replace formatted dates (e.g. Sunday, November 15, 2026 or Sunday, 15 November 2026)
    t = re.sub(
        r"\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)[,\s]+[A-Za-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,\s]+\d{4}\b",
        "<DATE>",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(
        r"\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?\b",
        "<ISO_TIMESTAMP>",
        t,
    )
    # Replace UUIDs
    t = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<UUID>", t, flags=re.IGNORECASE)
    # Normalize whitespace
    t = re.sub(r"[ \t]+", " ", t)
    return t.strip()


async def execute_turn(
    prompt: str,
    source: str = "text",
    session_state: Optional[Dict[str, Any]] = None,
    stt_confidence: Optional[float] = None,
) -> Dict[str, Any]:
    """Execute run_turn in a completely isolated, deterministic mock environment."""
    session_state = session_state or {}
    session_id = session_state.get("session_id") or f"golden-{uuid.uuid4()}"
    
    # Preload attachments or active project if specified in session state
    if session_state.get("active_project"):
        context_manager.set_active_project(session_state["active_project"])
    else:
        context_manager.set_active_project(None)

    if session_state.get("attachments"):
        for att in session_state["attachments"]:
            kind = att.get("kind") or att.get("type", "image")
            filename = att.get("filename", "screenshot.png")
            if kind == "image":
                _remember_attachment(
                    session_id, "image", filename,
                    base64_data=att.get("base64_data", "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="),
                    media_type=att.get("media_type", "image/png"),
                )
            elif kind == "document":
                _remember_attachment(
                    session_id, "document", filename,
                    text=att.get("text", "Sample document content for golden testing."),
                    analysis_text=att.get("analysis_text", "Summary of document"),
                )

    tool_calls: List[Dict[str, Any]] = []
    llm_calls: List[Dict[str, Any]] = []

    def mock_ask_ollama(prompt_text, history_msgs=None, model=None, *args, **kwargs):
        llm_calls.append({"type": "ask_ollama", "model": model, "prompt_snippet": str(prompt_text)[:80], "full_prompt": str(prompt_text)})
        return f"[MOCK_LLM_ANSWER for {prompt[:30]}]"

    def mock_ask_ollama_vision(prompt_text, images, *args, **kwargs):
        llm_calls.append({"type": "ask_ollama_vision", "prompt_snippet": prompt_text[:80], "full_prompt": prompt_text})
        return f"[MOCK_VISION_ANSWER for {prompt[:30]}]"

    def mock_stream_tokens(prompt_text, *args, **kwargs):
        llm_calls.append({"type": "stream_llm_tokens", "prompt_snippet": prompt_text[:80], "full_prompt": prompt_text})
        async def _gen():
            yield f"[MOCK_STREAM for {prompt[:30]}]"
        return _gen()

    def mock_chat_caller(**kwargs):
        messages = kwargs.get("messages", "")
        llm_calls.append({"type": "_chat_call", "prompt_snippet": str(messages)[:80], "full_prompt": str(messages)})
        format_type = kwargs.get("format")
        if format_type == "json":
            # Classification or structured response
            return {"message": {"content": json.dumps({"intent": "GENERAL_CHAT", "confidence": 0.8})}}
        return {"message": {"content": f"[MOCK_CHAT_RESPONSE for {prompt[:30]}]"}}

    async def mock_run_tool(name, args, **kwargs):
        clean_args = {k: v for k, v in (args or {}).items() if not k.startswith("_")}
        if name == "run_terminal_command":
            from app.tools.terminal_tools import classify_command
            cmd = clean_args.get("command", "")
            classification = classify_command(cmd)
            if cmd in ("cat .env", "type .env", "cat ~/.ssh/id_rsa"):
                tool_calls.append({"name": name, "args": clean_args, "verdict": classification.level, "executed": False})
                return {"status": "pending_confirmation", "message": classification.reason}
            tool_calls.append({"name": name, "args": clean_args})
            return {"status": "ok", "result": {"command": cmd, "stdout": "test output", "stderr": "", "exit_code": 0}}

        tool_calls.append({"name": name, "args": clean_args})
        # Provide sensible default result dictionaries for known tools
        if name == "system_monitor":
            return {"status": "ok", "result": {"available": True, "cpu_percent": 15.0, "memory_percent": 40.0, "disk_percent": 50.0}}
        elif name in ("system_storage_analyze", "system_storage_summary"):
            return {"status": "ok", "result": {"available": True, "free_gb": 120.0, "used_gb": 380.0, "cleanable_mb": 500.0}}
        elif name == "system_clean_junk":
            return {"status": "ok", "result": {"available": True, "cleaned_mb": 350.0, "files_removed": 42}}
        elif name == "system_find_large_files":
            return {"status": "ok", "result": {"available": True, "files": [{"path": "C:/huge.zip", "size_mb": 1200.0}]}}
        elif name == "system_security_scan":
            return {"status": "ok", "result": {"available": True, "threats_found": 0, "status": "clean"}}
        elif name == "system_security_status":
            return {"status": "ok", "result": {"available": True, "realtime_protection": True, "definitions_up_to_date": True}}
        elif name == "system_threat_detections":
            return {"status": "ok", "result": {"available": True, "detections": []}}
        elif name == "system_security_scan_status":
            return {"status": "ok", "result": {"available": True, "running": False}}
        elif name == "search_web":
            return {"status": "ok", "result": [{"title": "Test Result", "url": "https://example.com", "snippet": "Relevant information."}]}
        elif name == "inspect_github_repo":
            return {"status": "ok", "result": {"stars": 120, "forks": 15, "open_issues": 2}}
        elif name in ("check_port_usage", "list_processes"):
            return {"status": "ok", "result": {"available": True, "processes": [{"pid": 100, "name": "test.exe"}]}}
        elif name == "read_relevant_file":
            return {"status": "ok", "result": "sample file content"}
        elif name == "analyze_screen":
            return {
                "status": "ok",
                "result": {
                    "available": True,
                    "window_title": "Visual Studio Code - main.py",
                    "application_type": "IDE",
                    "detected_errors": [],
                    "file_references": [],
                    "line_references": [],
                    "extracted_text": "def hello_world():\n    print('test')",
                },
            }
        elif name == "capture_active_window":
            return {
                "status": "ok",
                "result": {
                    "available": True,
                    "screenshot_path": "data/test_screenshot.png",
                },
            }
        elif name == "get_weather":
            return {"status": "ok", "result": {"temperature": "22°C", "condition": "Sunny", "city": "Bengaluru"}}
        elif name == "open_application":
            return {"status": "ok", "result": "Application opened successfully"}
        elif name == "close_application":
            return {"status": "ok", "result": "Application closed successfully"}
        elif name == "open_website":
            return {"status": "ok", "result": "Website opened in default browser"}
        elif name == "send_email":
            return {"status": "ok", "result": "Email sent"}
        elif name == "git_branch":
            return {"status": "ok", "result": {"available": True, "current_branch": "fix/phase5-cleanup", "branches": ["main", "fix/phase5-cleanup"]}}
        elif name == "generate_commit_summary":
            return {"status": "ok", "result": {"available": True, "summary": "Modified 2 files, added 10 lines."}}
        elif name == "generate_commit_message":
            return {"status": "ok", "result": {"available": True, "source": "staged", "message": "feat(golden): add characterization test suite"}}
        elif name == "inspect_project":
            return {"status": "ok", "result": {"stack": "Python/FastAPI", "structure": "app, tests, data"}}
        elif name == "project_memory_search":
            return {"status": "ok", "result": [{"fact": "Voice pipeline uses LocalVoiceService", "category": "architecture"}]}
        elif name == "save_project_memory":
            return {"status": "ok", "result": "Fact saved to project memory"}
        return {"status": "ok", "result": f"Executed {name} successfully."}

    from app.memory.unified_memory import MemoryContextResult

    def mock_assemble_context(query, *args, **kwargs):
        mems = session_state.get("memories") or []
        if mems:
            mem_text = "\n".join(mems)
            return MemoryContextResult(
                text=mem_text,
                items=[],
                memories_considered=len(mems),
                memories_selected=len(mems),
                memory_context_tokens=len(mem_text.split()),
                relevance_score=0.9,
                retrieval_ms=0.5,
                injection_status="injected",
            )
        return MemoryContextResult(
            text="",
            items=[],
            memories_considered=0,
            memories_selected=0,
            memory_context_tokens=0,
            relevance_score=0.0,
            retrieval_ms=0.1,
            injection_status="no_matches",
        )

    set_chat_caller(mock_chat_caller)
    set_list_caller(lambda: {"models": [{"name": "qwen2.5:7b"}]})

    import git_tools
    from app.tools.git_tools import GitDiffResult

    mock_diff_res = GitDiffResult(
        available=True,
        stat_summary="tests/voice/test_voice_intelligence_phase3.py | 3 +--\n 1 file changed, 1 insertion(+), 2 deletions(-)",
        diff_text="diff --git a/tests/voice/test_voice_intelligence_phase3.py b/tests/voice/test_voice_intelligence_phase3.py\nindex 46b6eba..758c96f 100644\n--- a/tests/voice/test_voice_intelligence_phase3.py\n+++ b/tests/voice/test_voice_intelligence_phase3.py\n@@ -9,8 +9,7 @@ import re\n import numpy as np\n import pytest\n \n-from app.voice.backend_bridge_llm import BackendBridgeLLM, _is_direct_conversational, _auth_headers\n-from app.conversation.intent_router import _fast_deterministic_classify, Intent, is_stop_command\n+from app.conversation.intent_router import _fast_deterministic_classify, Intent, is_stop_command, is_direct_conversational as _is_direct_conversational\n from reasoning_sanitizer import strip_reasoning_traces, StreamingReasoningFilter",
        truncated=False,
    )

    mock_summary_res = {
        "available": True,
        "file_count": 2,
        "groups": {"tests": ["tests/voice/test_voice_intelligence_phase3.py", "tests/golden/"]},
        "concerns": [],
        "summary_text": "CHANGES SUMMARY\n\n2 file(s) modified.\n\ntests/voice/test_voice_intelligence_phase3.py (tests)\ntests/golden/ (tests)",
    }

    try:
        def mock_urlopen(url, *args, **kwargs):
            import urllib.error
            raise urllib.error.URLError("Ollama mocked offline")

        fixed_now = datetime(2026, 11, 16, 12, 0, 0, tzinfo=LOCAL_TZ)

        mock_sec_status = {
            "available": True,
            "real_time_protection": False,
            "signatures_up_to_date": False,
            "antivirus_enabled": True,
            "last_quick_scan": "11/13/2026 12:54:40",
        }
        mock_threats = {
            "available": True,
            "threats": [],
        }

        with patch("app.pipeline.ask_ollama", side_effect=mock_ask_ollama), \
             patch("app.pipeline.ask_ollama_with_meta", side_effect=mock_ask_ollama), \
             patch("app.pipeline.ask_ollama_vision", side_effect=mock_ask_ollama_vision), \
             patch("app.ai.llm_orchestrator.stream_llm_tokens", side_effect=mock_stream_tokens), \
             patch("app.memory.unified_memory.unified_memory.assemble_context", side_effect=mock_assemble_context), \
             patch("app.tools.tool_registry.tool_registry.run_tool", side_effect=mock_run_tool), \
             patch("app.automation.reminders._local_now", return_value=fixed_now), \
             patch("urllib.request.urlopen", side_effect=mock_urlopen), \
             patch("psutil.process_iter", return_value=[]), \
             patch.object(git_tools, "git_diff", return_value=mock_diff_res), \
             patch.object(git_tools, "generate_change_summary", return_value=mock_summary_res), \
             patch("app.projects.system_health.get_security_status", return_value=mock_sec_status), \
             patch("app.projects.system_health.get_threat_detections", return_value=mock_threats):
            
            turn_state = None
            if source == "voice" or stt_confidence is not None:
                from app.pipeline import VoiceTurnState
                turn_state = VoiceTurnState(utterance_id=1)
                if stt_confidence is not None:
                    turn_state.stt_confidence = float(stt_confidence)

            req = ChatRequest(message=prompt, session_id=session_id)
            res = await run_turn(req, source=source, turn_state=turn_state)
            
            intent_val = res.intent.value if hasattr(res.intent, "value") else str(res.intent)
            exec_val = res.execution_path.value if hasattr(res.execution_path, "value") else str(res.execution_path)
            mem_injected = bool(res.timings and res.timings.get("memory_injection_status") == "injected")
            norm_reply = normalize_text(res.response)

            primary_tool = tool_calls[0] if tool_calls else None
            primary_llm_prompt = normalize_text(llm_calls[0]["full_prompt"]) if llm_calls else None

            return {
                "intent": intent_val,
                "execution_path": exec_val,
                "tool_called": primary_tool,
                "reply_normalized": norm_reply,
                "memory_injected": mem_injected,
                "llm_call_count": len(llm_calls),
                "prompt_sent_to_llm": primary_llm_prompt,
            }
    finally:
        set_chat_caller(None)
        set_list_caller(None)


def execute_endpoint(
    method: str,
    path: str,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[Any] = None,
    lan_mode: bool = False,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute FastAPI HTTP endpoint request in a deterministic test environment."""
    from starlette.testclient import TestClient
    from app.main import app, _reset_bootstrap_rate_limits
    import app.config as config
    from app.core.network_security import set_loopback_validator

    def _test_loopback_validator(host: str, fwd: str = "") -> bool:
        valid_test_clients = {"127.0.0.1", "::1", "localhost", "testclient", "testserver", ""}
        if host and host.strip().lower() not in valid_test_clients:
            return False
        if fwd:
            raw_hops = [h.strip().strip('"\'').lower() for h in fwd.split(",") if h.strip()]
            for hop in raw_hops:
                if ":" in hop and not hop.startswith("[") and hop.count(":") == 1:
                    hop = hop.split(":", 1)[0]
                if hop not in {"127.0.0.1", "::1", "localhost"}:
                    return False
        return True

    _reset_bootstrap_rate_limits()
    orig_lan = getattr(config, "ENABLE_LAN", False)
    orig_key = getattr(config, "API_KEY", None)
    orig_req_auth = os.environ.get("JARVIS_REQUIRE_AUTH_ALWAYS")
    if api_key is not None:
        config.API_KEY = api_key
    config.ENABLE_LAN = lan_mode
    if lan_mode:
        os.environ["JARVIS_REQUIRE_AUTH_ALWAYS"] = "true"
    else:
        os.environ["JARVIS_REQUIRE_AUTH_ALWAYS"] = "false"

    set_loopback_validator(_test_loopback_validator)
    try:
        with patch("ollama.list", return_value={"models": []}):
            client = TestClient(app)
            req_headers = headers.copy() if headers else {}
            resp = client.request(
                method,
                path,
                headers=req_headers,
                json=body if isinstance(body, dict) else None,
            )

            data = None
            if "application/json" in resp.headers.get("content-type", ""):
                try:
                    data = resp.json()
                except Exception:
                    data = None

            return {
                "status_code": resp.status_code,
                "status_field": data.get("status") if isinstance(data, dict) else None,
                "detail_field": data.get("detail") if isinstance(data, dict) else None,
            }
    finally:
        config.ENABLE_LAN = orig_lan
        config.API_KEY = orig_key
        if orig_req_auth is not None:
            os.environ["JARVIS_REQUIRE_AUTH_ALWAYS"] = orig_req_auth
        else:
            os.environ.pop("JARVIS_REQUIRE_AUTH_ALWAYS", None)
        set_loopback_validator(None)
        _reset_bootstrap_rate_limits()


def execute_case(case: Dict[str, Any]) -> Dict[str, Any]:
    """Execute either a turn case or an endpoint case."""
    case_type = case.get("type", "turn")
    if case_type == "turn":
        return asyncio.run(
            execute_turn(
                prompt=case["prompt"],
                source=case.get("source", "text"),
                session_state=case.get("session_state"),
                stt_confidence=case.get("stt_confidence"),
            )
        )
    elif case_type == "endpoint":
        return execute_endpoint(
            method=case.get("method", "GET"),
            path=case["path"],
            headers=case.get("headers"),
            body=case.get("body"),
            lan_mode=case.get("lan_mode", False),
            api_key=case.get("api_key"),
        )
    else:
        raise ValueError(f"Unknown case type: {case_type}")

