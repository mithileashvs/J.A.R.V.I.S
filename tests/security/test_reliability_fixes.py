"""
Targeted regression tests for the reliability fixes.

One class per issue fixed. Each test pins the SPECIFIC root cause that
was found, so a future change that reintroduces it fails here rather
than being discovered in live use again.
"""

import time
from unittest.mock import patch, MagicMock, AsyncMock

import pytest


@pytest.fixture
def jarvis_db_path(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "test_reliability.db"))
    return str(tmp_path / "test_reliability.db")


# ── Voice readiness ───────────────────────────────────────────────

class TestVoiceReadiness:
    def test_stages_and_ready_flag(self, monkeypatch, jarvis_db_path):
        from app.voice.agent_process import (
            _set_voice_stage,
            voice_is_ready,
            VOICE_STAGE_READY,
        )
        _set_voice_stage("not_started")
        assert voice_is_ready() is False
        _set_voice_stage("models_loading")
        assert voice_is_ready() is False
        _set_voice_stage("models_ready")
        assert voice_is_ready() is False, "models loaded != worker registered"
        _set_voice_stage(VOICE_STAGE_READY)
        assert voice_is_ready() is True
        _set_voice_stage("failed")
        assert voice_is_ready() is False

    @pytest.mark.asyncio
    async def test_wait_returns_immediately_when_agent_not_managed(self, jarvis_db_path):
        """No readiness signal to wait on -> never block the request."""
        from app.voice.agent_process import _set_voice_stage, wait_for_voice_ready
        _set_voice_stage("not_started")
        started = time.monotonic()
        assert await wait_for_voice_ready(timeout=5.0) is False
        assert time.monotonic() - started < 1.0

    @pytest.mark.asyncio
    async def test_wait_returns_true_once_ready(self, jarvis_db_path):
        from app.voice.agent_process import (
            _set_voice_stage,
            wait_for_voice_ready,
            VOICE_STAGE_READY,
        )
        _set_voice_stage("models_loading")
        import asyncio

        async def become_ready():
            await asyncio.sleep(0.1)
            _set_voice_stage(VOICE_STAGE_READY)

        asyncio.create_task(become_ready())
        assert await wait_for_voice_ready(timeout=5.0) is True

    def test_status_reports_voice_readiness_separately_from_process(self, monkeypatch, jarvis_db_path):
        import main
        from app.voice.agent_process import _set_voice_stage
        from memory import init_db
        init_db()
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient
        with TestClient(main.app) as client:
            _set_voice_stage("models_loading")
            body = client.get("/status").json()
        assert body["voice_ready"] is False
        assert body["voice_stage"] == "models_loading"

    def test_voice_ready_endpoint_rejects_unknown_stage(self, monkeypatch, jarvis_db_path):
        import main
        from memory import init_db
        init_db()
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient
        with TestClient(main.app) as client:
            assert client.post("/voice/ready", json={"stage": "totally-ready"}).status_code == 400
            ok = client.post("/voice/ready", json={"stage": "models_ready"})
            assert ok.status_code == 200
            assert ok.json()["ready"] is False

    def test_agent_cannot_self_declare_ready(self, monkeypatch, jarvis_db_path):
        """agent.py reports only what it directly observes."""
        import main
        from memory import init_db
        init_db()
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient
        with TestClient(main.app) as client:
            assert client.post("/voice/ready", json={"stage": "ready"}).status_code == 400


# ── Issue 3: application launch truthfulness ───────────────────────

class TestApplicationLaunch:
    def test_verified_launch_says_confirmed(self):
        import tools
        with patch.object(tools.subprocess, "Popen", return_value=MagicMock()), \
             patch.object(tools, "_running_process_names", side_effect=[set(), {"notepad.exe"}]), \
             patch.object(tools.platform, "system", return_value="Windows"):
            msg = tools._do_open_application("notepad")
        assert "confirmed running" in msg.lower() or "opened" in msg.lower()

    def test_unverifiable_launch_does_not_claim_success(self):
        """Popen succeeding is not evidence the app opened. This is the
        exact false-success the fix targets."""
        import tools
        with patch.object(tools, "_LAUNCH_VERIFY_TIMEOUT", 0.4), \
             patch.object(tools.subprocess, "Popen", return_value=MagicMock()), \
             patch.object(tools, "_running_process_names", return_value=set()), \
             patch.object(tools.platform, "system", return_value="Windows"):
            msg = tools._do_open_application("calculator")
        assert "doesn't appear to have started" in msg or "didn't start" in msg
        assert not msg.startswith("Opened")

    def test_missing_psutil_reports_requested_not_opened(self):
        import tools
        with patch.object(tools.subprocess, "Popen", return_value=MagicMock()), \
             patch.object(tools, "_running_process_names", return_value=None), \
             patch.object(tools.platform, "system", return_value="Windows"):
            msg = tools._do_open_application("notepad")
        assert "couldn't confirm" in msg
        assert not msg.startswith("Opened")

    def test_launch_failure_reports_the_real_reason(self):
        import tools
        with patch.object(tools.subprocess, "Popen", side_effect=OSError("access denied")), \
             patch.object(tools, "_running_process_names", return_value=set()), \
             patch.object(tools.platform, "system", return_value="Windows"):
            msg = tools._do_open_application("notepad")
        assert "access denied" in msg

    def test_nonexistent_target_path_is_refused_not_claimed(self):
        """'open VS Code with the LiveScreen project on desktop' must not
        report success when that folder isn't there."""
        import tools
        with patch.object(tools.platform, "system", return_value="Windows"):
            msg = tools._do_open_application(r"vs code C:\definitely\not\here")
        assert "doesn't exist" in msg

    def test_app_and_path_are_split_correctly(self):
        import tools
        assert tools._split_launch_target("notepad") == ("notepad", None)
        assert tools._split_launch_target("visual studio code") == ("visual studio code", None)
        key, target = tools._split_launch_target(r"vs code C:\Users\me\Desktop\LiveScreen")
        assert key == "vs code"
        assert target == r"C:\Users\me\Desktop\LiveScreen"

    def test_vscode_is_launchable_at_all(self):
        import tools
        for alias in ("vs code", "vscode", "visual studio code"):
            assert alias in tools._APP_LAUNCH_MAP

    def test_calculator_verifies_against_the_real_process_name(self):
        """calc.exe is a shim that exits; CalculatorApp.exe is the app."""
        import tools
        assert "calculatorapp.exe" in tools._APP_PROCESS_NAMES["calculator"]

    def test_permission_level_is_still_confirm(self):
        from tool_registry import tool_registry
        from permissions import PermissionLevel
        # Request 6 architecture: base registration is SAFE for allowlisted apps,
        # but untrusted / unknown applications require CONFIRM via dynamic_classifier.
        spec = tool_registry.get("open_application")
        assert spec is not None
        assert spec.dynamic_classifier is not None
        level, reason = spec.dynamic_classifier({"app_name": "malicious_script.bat"})
        assert level == PermissionLevel.CONFIRM


# ── Issue 4 + 9: intent routing ────────────────────────────────────

class TestIntentRouting:
    def test_previously_dead_handlers_are_now_reachable(self):
        import intent_router as ir
        for name in ("SYSTEM_MONITOR", "PROJECT_MEMORY", "FILE_OPERATION", "APP_LAUNCH"):
            result = ir.IntentResult(
                intent=ir.Intent[name], confidence=0.9,
                requires_tools=True, requires_confirmation=False,
            )
            assert ir.route_intent(result) == ir.Intent[name]


    def test_router_and_main_agree_on_handled_intents(self):
        """The disconnect was these two sets disagreeing."""
        import io
        import intent_router as ir
        main_src = io.open("main.py", encoding="utf-8").read()
        block = main_src.split("_HANDLED_INTENTS = (")[1].split("\n        )")[0]
        for intent in ir._IMPLEMENTED_INTENTS:
            if intent is ir.Intent.GENERAL_CHAT:
                continue
            assert f"Intent.{intent.name}" in block, f"{intent.name} routed but not handled in main.py"

    def test_app_launch_extraction(self):
        from app.conversation.turn_helpers import _extract_app_name
        assert _extract_app_name("open calculator") == "calculator"
        assert _extract_app_name("please launch Notepad for me") == "Notepad"
        assert _extract_app_name("Jarvis, open the calculator") == "calculator"
        assert "LiveScreen" in _extract_app_name(
            "open VS Code with the LiveScreen project on desktop"
        )


class TestResearchFallback:
    def test_research_has_real_subsystem_or_unimplemented_falls_back(self):
        import intent_router as ir
        # Research mode is implemented in P2 Phase 2
        assert ir.Intent.RESEARCH in ir._IMPLEMENTED_INTENTS
        result_res = ir.IntentResult(
            intent=ir.Intent.RESEARCH, confidence=0.9,
            requires_tools=True, requires_confirmation=False,
        )
        assert ir.route_intent(result_res) == ir.Intent.RESEARCH

        # Any intent without an implemented subsystem falls back to GENERAL_CHAT
        result_unimpl = ir.IntentResult(
            intent="NONEXISTENT_SUBSYSTEM", confidence=0.9,
            requires_tools=False, requires_confirmation=False,
        )
        assert ir.route_intent(result_unimpl) == ir.Intent.GENERAL_CHAT


# ── Issue 4b: entity type resolution ───────────────────────────────

class TestEntityResolution:
    def _candidates(self, image_at=None, doc_at=None):
        from core import entity_resolver as er
        return {
            er.IMAGE: {"stored_at": image_at, "filename": "shot.png"} if image_at else None,
            er.DOCUMENT: {"stored_at": doc_at, "filename": "spec.pdf"} if doc_at else None,
        }

    def test_explicit_project_beats_a_recent_image(self):
        """THE reported bug: 'analyze this project' answered about the
        last uploaded image, because both word lists contained 'this'."""
        from core import entity_resolver as er
        out = er.resolve("Analyze this project", self._candidates(image_at=time.time()))
        assert out.entity_type != er.IMAGE

    def test_explicit_pdf_beats_a_more_recent_image(self):
        from core import entity_resolver as er
        now = time.time()
        out = er.resolve("Analyze this PDF", self._candidates(image_at=now, doc_at=now - 600))
        assert out.entity_type == er.DOCUMENT
        assert out.confidence == 1.0

    def test_explicit_image_beats_a_more_recent_document(self):
        from core import entity_resolver as er
        now = time.time()
        out = er.resolve("Analyze this image", self._candidates(image_at=now - 600, doc_at=now))
        assert out.entity_type == er.IMAGE

    def test_bare_reference_uses_recency_not_a_fixed_priority(self):
        from core import entity_resolver as er
        now = time.time()
        assert er.resolve("what is its status?", self._candidates(image_at=now, doc_at=now - 600)).entity_type == er.IMAGE
        assert er.resolve("what is its status?", self._candidates(image_at=now - 600, doc_at=now)).entity_type == er.DOCUMENT

    def test_named_type_with_nothing_behind_it_resolves_to_nothing(self):
        from core import entity_resolver as er
        out = er.resolve("Analyze this PDF", self._candidates(image_at=time.time()))
        assert out.entity_type is None, "must not silently answer about the image instead"

    def test_two_named_types_are_ambiguous_not_guessed(self):
        from core import entity_resolver as er
        now = time.time()
        out = er.resolve("compare this image with the pdf", self._candidates(image_at=now, doc_at=now - 1))
        assert out.entity_type is None
        assert len(out.ambiguous_types) == 2

    def test_non_referential_message_is_left_alone(self):
        from core import entity_resolver as er
        out = er.resolve("what is the capital of France", self._candidates(image_at=time.time()))
        assert out.was_referential is False

    def test_documentation_is_not_a_document(self):
        from core import entity_resolver as er
        assert er.detect_entity_type("write documentation") is None

    def test_word_boundaries_on_project(self):
        from core import entity_resolver as er
        assert er.detect_entity_type("explain the projection matrix") is None


# ── Issue 7: security scan truthfulness ────────────────────────────

class TestSecurityScanTruthfulness:
    def setup_method(self):
        import system_health as sh
        sh._scan_tracker.update({
            "state": sh.SCAN_NOT_STARTED, "scan_type": None,
            "started_at": None, "baseline_end_time": None, "reason": None,
        })

    def test_always_on_defender_service_is_not_a_running_scan(self):
        """MsMpEng.exe is resident on every Windows box; counting it made
        is_scan_running() constantly True, so no scan ever started."""
        import system_health as sh
        fake = MagicMock()
        fake.process_iter.return_value = [MagicMock(info={"name": "MsMpEng.exe"})]
        with patch.dict("sys.modules", {"psutil": fake}):
            assert sh.is_scan_running() is False

    def test_actual_scan_process_is_detected(self):
        import system_health as sh
        fake = MagicMock()
        fake.process_iter.return_value = [MagicMock(info={"name": "MpCmdRun.exe"})]
        with patch.dict("sys.modules", {"psutil": fake}):
            assert sh.is_scan_running() is True

    def test_no_threats_is_never_claimed_while_running(self):
        import system_health as sh
        sh._scan_tracker.update({"state": sh.SCAN_RUNNING, "started_at": time.time(),
                                 "baseline_end_time": "2026-01-01T00:00:00"})
        status = {"available": True, "antivirus_enabled": True,
                  "realtime_protection_enabled": True,
                  "last_quick_scan": "2026-01-01T00:00:00"}
        report = sh.format_security_report(status, {"available": True, "threats": []},
                                           {"available": True, "started": True, "scan_type": "quick"})
        assert "No threats detected" not in report
        assert "in progress" in report.lower()

    def test_failed_threat_query_is_not_reported_as_clean(self):
        import system_health as sh
        status = {"available": True, "antivirus_enabled": True,
                  "realtime_protection_enabled": True, "last_quick_scan": "x"}
        report = sh.format_security_report(
            status, {"available": False, "reason": "Defender module missing"}, None)
        assert "No threats detected" not in report
        assert "unavailable" in report.lower()

    def test_completed_scan_may_report_clean(self):
        import system_health as sh
        sh._scan_tracker.update({"state": sh.SCAN_COMPLETED})
        status = {"available": True, "antivirus_enabled": True,
                  "realtime_protection_enabled": True, "last_quick_scan": "x"}
        report = sh.format_security_report(status, {"available": True, "threats": []}, None)
        assert "no threats detected" in report.lower()

    def test_status_read_without_a_scan_says_so(self):
        import system_health as sh
        status = {"available": True, "antivirus_enabled": True,
                  "realtime_protection_enabled": True, "last_quick_scan": "x"}
        report = sh.format_security_report(status, {"available": True, "threats": []}, None)
        assert "no new scan was run" in report.lower()

    def test_state_advances_to_completed_only_when_defender_timestamp_moves(self):
        import system_health as sh
        sh._scan_tracker.update({"state": sh.SCAN_RUNNING, "started_at": time.time(),
                                 "baseline_end_time": "2026-01-01T00:00:00"})
        unchanged = {"available": True, "last_quick_scan": "2026-01-01T00:00:00"}
        assert sh.get_scan_state(unchanged)["state"] == sh.SCAN_RUNNING
        moved = {"available": True, "last_quick_scan": "2026-06-01T12:00:00"}
        assert sh.get_scan_state(moved)["state"] == sh.SCAN_COMPLETED

    def test_real_threats_are_still_reported(self):
        import system_health as sh
        status = {"available": True, "antivirus_enabled": True,
                  "realtime_protection_enabled": True, "last_quick_scan": "x"}
        threats = {"available": True, "threats": [
            {"name": "EICAR_Test_File", "affected_paths": [r"C:\tmp\eicar.com"],
             "action_succeeded": True}]}
        report = sh.format_security_report(status, threats, None)
        assert "EICAR_Test_File" in report

    def test_no_findings_are_manufactured(self):
        import system_health as sh
        status = {"available": True, "antivirus_enabled": True,
                  "realtime_protection_enabled": True, "last_quick_scan": "x"}
        report = sh.format_security_report(status, {"available": True, "threats": []}, None)
        assert "⚠" not in report


# ── Issue 8: storage claims are grounded ───────────────────────────

class TestStorageClaims:
    @pytest.mark.asyncio
    async def test_truncated_scan_is_reported_as_a_lower_bound(self):
        import proactive_engine as pe
        engine = pe.ProactiveEngine()
        analysis = {
            "available": True,
            "reclaimable_bytes": 10 * (1024 ** 3),
            "categories": [
                {"key": "temp_files", "label": "Temporary Files", "classification": "SAFE_TO_CLEAN",
                 "size_bytes": 10 * (1024 ** 3), "file_count": 900, "paths": [r"C:\Temp"],
                 "scan_truncated": True},
            ],
            "insights": [],
        }
        captured = {}

        async def fake_process(event_id, condition, factory):
            if condition:
                captured["event"] = factory()

        with patch("system_health.analyze_storage", return_value=analysis), \
             patch.object(engine, "_process", side_effect=fake_process):
            await engine._check_storage_cleanup()

        ev = captured["event"]
        assert "at least" in ev.message
        assert ev.evidence["scan_truncated"] is True
        assert ev.evidence["categories"][0]["paths"] == [r"C:\Temp"]

    @pytest.mark.asyncio
    async def test_complete_scan_states_the_figure_plainly(self):
        import proactive_engine as pe
        engine = pe.ProactiveEngine()
        analysis = {
            "available": True,
            "reclaimable_bytes": 9 * (1024 ** 3),
            "categories": [
                {"key": "browser_cache", "label": "Browser Cache", "classification": "SAFE_TO_CLEAN",
                 "size_bytes": 9 * (1024 ** 3), "file_count": 100, "paths": [r"C:\Cache"],
                 "scan_truncated": False},
            ],
            "insights": [],
        }
        captured = {}

        async def fake_process(event_id, condition, factory):
            if condition:
                captured["event"] = factory()

        with patch("system_health.analyze_storage", return_value=analysis), \
             patch.object(engine, "_process", side_effect=fake_process):
            await engine._check_storage_cleanup()

        ev = captured["event"]
        assert "at least" not in ev.message
        assert "Browser Cache" in ev.message

    def test_no_pyc_or_pyo_assumptions_anywhere(self):
        """The .pyc/.pyo talk was ungrounded: nothing scans for them."""
        import io
        src = io.open("system_health.py", encoding="utf-8").read()
        assert ".pyo" not in src
        for cat in ("temp_files", "browser_cache", "crash_dumps", "recycle_bin"):
            assert cat in src


# ── Issue 11 (superseded): see TestClearScopedToOneSession below ───
#
# The two tests that used to live here (test_watermark_hides_all_prior_
# sessions_from_history, test_clear_endpoint_sets_a_watermark) pinned a
# GLOBAL watermark on /sessions/clear. That was a workaround for
# loadConversationHistory() calling GET /history with no session_id
# (get_all_history()) on every page load, which restored old messages
# into the right-side panel on restart.
#
# A later requirement made the watermark actively wrong: Chat History
# (a 5th popup listing PREVIOUS sessions) must keep every prior
# conversation available after any single conversation is cleared or
# after a restart — but a global watermark hid ALL prior sessions the
# moment ANY one conversation was cleared, which directly breaks that.
#
# The actual fix ended up being upstream of the watermark entirely:
# the frontend no longer calls loadConversationHistory() on load at
# all (see frontend/app.js), so nothing needs to be globally suppressed
# for the right-side panel to start empty. /sessions/clear was reverted
# to scope its clear to just the requested session_id — see
# TestClearScopedToOneSession and TestChatHistoryReflectsSessionChanges
# in test_chat_history_popup.py for the current, correct behavior.
class TestUnsetWatermarkReturnsEverything:
    def test_unset_watermark_returns_everything(self, jarvis_db_path, monkeypatch):
        import memory
        monkeypatch.setattr(memory, "DB_PATH", jarvis_db_path)
        memory.init_db()
        assert memory.get_history_watermark() is None
        memory.create_session("s")
        memory.save_message("s", "user", "hello")
        assert len(memory.get_all_history(limit=10)) == 1


# ── Issue 6: status describes what is actually running ─────────────

class TestStatusNaming:
    def test_status_reports_ollama(self, monkeypatch, jarvis_db_path):
        import main
        from memory import init_db
        init_db()
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient
        with TestClient(main.app) as client:
            body = client.get("/status").json()
        assert "ollama" in body
        assert body["engine"].startswith("ollama/")
        # Back-compat alias carries the same Ollama value, not a
        # separate (nonexistent) Gemini status.
        assert body["gemini"] == body["ollama"]

    def test_no_gemini_config_remains(self):
        import config
        assert not hasattr(config, "GOOGLE_API_KEY")
        assert not hasattr(config, "GEMINI_MODEL")
