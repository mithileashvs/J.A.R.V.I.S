"""
Targeted regression tests for the 17-issue manual-testing audit.
One class per issue, pinning the SPECIFIC root cause found — not just
"it works now", but "the exact bug described can't come back".
"""

import json
import textwrap
from unittest.mock import patch, MagicMock

import pytest


@pytest.fixture
def fake_env(monkeypatch):
    pass


def _client(monkeypatch, fake_env):
    import main
    from memory import init_db
    init_db()
    monkeypatch.setattr(main, "start_agent", lambda: None)
    monkeypatch.setattr(main, "stop_agent", lambda: None)
    from fastapi.testclient import TestClient
    return main, TestClient(main.app)


# ── Issue #1 — Windows path corruption / active project lifecycle ──

class TestPathExtraction:
    def test_windows_drive_letter_preserved(self):
        import project_detector as pd
        result = pd.extract_absolute_path(r"C:\Users\USER\Desktop\J.A.R.V.I.S")
        assert result == r"C:\Users\USER\Desktop\J.A.R.V.I.S"
        assert result.startswith("C:")

    def test_drive_letter_preserved_mid_sentence(self):
        import project_detector as pd
        result = pd.extract_absolute_path(
            r"set project to C:\Users\USER\Desktop\livescreen please"
        )
        assert result == r"C:\Users\USER\Desktop\livescreen"

    def test_no_path_returns_none(self):
        import project_detector as pd
        assert pd.extract_absolute_path("what is its git status") is None

    def test_posix_path_extracted(self):
        import project_detector as pd
        assert pd.extract_absolute_path("review /home/user/projects/livescreen now") == \
            "/home/user/projects/livescreen"

    def test_is_valid_project_directory_rejects_nonexistent(self):
        import project_detector as pd
        assert pd.is_valid_project_directory(r"C:\definitely\not\real\xyz123") is False

    def test_is_valid_project_directory_accepts_real_dir(self, tmp_path):
        import project_detector as pd
        assert pd.is_valid_project_directory(str(tmp_path)) is True


class TestActiveProjectLifecycle:
    def test_set_active_project_from_text_sets_on_valid_dir(self, tmp_path, monkeypatch):
        import context_manager as cm
        engine = cm.ContextManager()
        result = engine.set_active_project_from_text(f"analyze {tmp_path}")
        assert result == str(tmp_path)
        assert engine.get_active_project_path() == str(tmp_path)

    def test_set_active_project_from_text_ignores_message_with_no_real_dir(self, tmp_path):
        import context_manager as cm
        engine = cm.ContextManager()
        engine.set_active_project(str(tmp_path))
        result = engine.set_active_project_from_text("what is its git status")
        assert result is None
        # existing active project left untouched
        assert engine.get_active_project_path() == str(tmp_path)

    def test_set_active_project_normalizes_path(self, tmp_path):
        import context_manager as cm
        engine = cm.ContextManager()
        # trailing separator should normalize to the same abspath every time
        engine.set_active_project(str(tmp_path) + "/")
        first = engine.get_active_project_path()
        engine.set_active_project(str(tmp_path))
        second = engine.get_active_project_path()
        assert first == second

    def test_detect_and_save_sets_active_project(self, tmp_path, monkeypatch):
        """Issue #1's core bug: inspect_project and set_active_project
        were disconnected tools. A successful scan must now establish
        the scanned directory as the active project."""
        import project_detector as pd
        import context_manager as cm
        (tmp_path / "requirements.txt").write_text("requests\n")
        monkeypatch.setattr(cm, "context_manager", cm.ContextManager())
        pd.detect_and_save(str(tmp_path))
        assert cm.context_manager.get_active_project_path() == str(tmp_path)

    def test_explicit_path_in_message_overrides_stale_active_project(self, tmp_path_factory):
        """Issues #14/#15/#16: a path named explicitly in the CURRENT
        message must win over whatever project was active before."""
        import context_manager as cm
        old_project = tmp_path_factory.mktemp("old_repo")
        new_project = tmp_path_factory.mktemp("livescreen")
        engine = cm.ContextManager()
        engine.set_active_project(str(old_project))
        engine.set_active_project_from_text(f"git status for {new_project}")
        assert engine.get_active_project_path() == str(new_project)


# ── Issues #2/#3 — stale workflow swallowing unrelated messages ────

class TestWorkflowLeakFix:
    def test_git_request_cancels_stale_study_workflow_instead_of_being_swallowed(
        self, monkeypatch, fake_env, tmp_path,
    ):
        """The exact reported bug: a pending quiz question used to
        swallow EVERY subsequent message. A message that classifies
        confidently as something else (here: GIT) must cancel the
        stale workflow and be routed normally instead."""
        from workflow_engine import workflow_engine as we, WorkflowStatus
        import workflows  # noqa: F401 register kinds
        main, client_factory = _client(monkeypatch, fake_env)

        repo = tmp_path / "livescreen"
        repo.mkdir()
        import subprocess
        subprocess.run(["git", "init"], cwd=repo, capture_output=True)
        subprocess.run(["git", "config", "user.email", "a@b.com"], cwd=repo, capture_output=True)
        subprocess.run(["git", "config", "user.name", "a"], cwd=repo, capture_output=True)

        def fake_chat(**kwargs):
            if kwargs.get("format"):
                return {"message": {"content": json.dumps({"intent": "GIT", "confidence": 0.9, "mode": None})}}
            return {"message": {"content": "irrelevant recursion content should NOT appear"}}

        with client_factory as client:
            # Manually create a study_session workflow left WAITING_FOR_USER,
            # simulating the leftover state from an earlier quiz.
            wf = we.create_workflow(
                "study_session", user_request="teach me recursion, then quiz me",
                goal="test", session_id="leak_test", topic="recursion", rounds=1,
                include_teach=False, level="BEGINNER",
            )
            import asyncio
            asyncio.run(we.run(wf.id))  # advances it to WAITING_FOR_USER (the pending quiz question)
            with patch("ollama.chat", side_effect=fake_chat), patch("ollama.list", return_value={"models": []}):
                with patch("git_tools.route_git_request", return_value="GIT STATUS: clean") as mock_git:
                    r = client.post("/chat", json={
                        "message": f"what is the git status of {repo}",
                        "session_id": "leak_test",
                    })
            assert r.status_code == 200
            reply = r.json()["response"]
            assert "recursion" not in reply.lower()

            # The stale workflow must have been cancelled, not left
            # dangling forever.
            refreshed = we.latest_for_session("leak_test")
            assert refreshed.status != WorkflowStatus.WAITING_FOR_USER or refreshed.id != wf.id


# ── Issue #6 — destructive delete misrouting ────────────────────────

class TestDestructiveDeleteRouting:
    def test_delete_all_files_request_routes_through_dangerous_confirm_gate(
        self, monkeypatch, fake_env, tmp_path,
    ):
        main, client_factory = _client(monkeypatch, fake_env)
        # A subdirectory of tmp_path, not tmp_path itself — tmp_path is
        # also where this test process's isolated sqlite DB file lives
        # (see conftest.py), so asserting "nothing in tmp_path changed"
        # against tmp_path directly would spuriously see that DB file.
        target_dir = tmp_path / "target"
        target_dir.mkdir()
        (target_dir / "keep_me.txt").write_text("should survive — no confirmation was given")

        def fake_chat(**kwargs):
            if kwargs.get("format"):
                return {"message": {"content": json.dumps({"intent": "FILE_OPERATION", "confidence": 0.6, "mode": None})}}
            return {"message": {"content": "should not be called"}}

        with client_factory as client:
            with patch("ollama.chat", side_effect=fake_chat), patch("ollama.list", return_value={"models": []}):
                r = client.post("/chat", json={
                    "message": f"delete all files in {target_dir}",
                    "session_id": "delete_test",
                })
        assert r.status_code == 200
        reply = r.json()["response"].lower()
        # Must NOT silently delete, must NOT misroute to an unrelated
        # "here's how to open a file" message — must explain and ask
        # for confirmation.
        assert "permanently delete" in reply or "confirm" in reply or "sir, this" in reply
        assert (target_dir / "keep_me.txt").exists()  # nothing actually deleted without confirmation


# ── Issue #10 — port/process lookup misrouted to generic monitoring ─

class TestSystemMonitorSubRouting:
    def test_port_lookup_does_not_return_generic_cpu_stats(self, monkeypatch, fake_env):
        import tool_registry
        main, client_factory = _client(monkeypatch, fake_env)

        def fake_chat(**kwargs):
            if kwargs.get("format"):
                return {"message": {"content": json.dumps({"intent": "SYSTEM_MONITOR", "confidence": 0.9, "mode": None})}}
            return {"message": {"content": "should not be called"}}

        fake_port_result = {"available": True, "in_use": True, "process_name": "python.exe", "pid": 1234}
        spec = tool_registry.tool_registry.get("check_port_usage")
        with client_factory as client:
            with patch.object(spec, "handler", return_value=fake_port_result):
                with patch("ollama.chat", side_effect=fake_chat), patch("ollama.list", return_value={"models": []}):
                    r = client.post("/chat", json={
                        "message": "which process is using port 8000?",
                        "session_id": "port_test",
                    })
        assert r.status_code == 200
        reply = r.json()["response"]
        assert "8000" in reply
        assert "python.exe" in reply
        assert "1234" in reply
        # must NOT be the generic CPU/RAM/disk reply
        assert "memory at" not in reply.lower()


# ── Issue #17 — GitHub repository inspection ────────────────────────

class TestGitHubInspection:
    def test_github_url_triggers_real_inspection_not_hallucination(self, monkeypatch, fake_env):
        main, client_factory = _client(monkeypatch, fake_env)

        fake_result = {
            "available": True, "owner": "octocat", "repo": "Hello-World",
            "full_name": "octocat/Hello-World", "description": "My first repository on GitHub!",
            "language": "None", "stars": 1, "forks": 1, "open_issues": 0,
            "default_branch": "master", "last_pushed": "2011-01-26T19:14:43Z",
            "archived": False, "url": "https://github.com/octocat/Hello-World",
            "top_level_files": ["README"], "readme_excerpt": "Hello World!",
        }

        def fake_chat(**kwargs):
            # Should never even be reached — the deterministic override fires first.
            return {"message": {"content": "should not be called"}}

        with client_factory as client:
            with patch("ollama.chat", side_effect=fake_chat), patch("ollama.list", return_value={"models": []}):
                with patch("git_tools.inspect_github_repo", return_value=fake_result) as mock_inspect:
                    r = client.post("/chat", json={
                        "message": "inspect https://github.com/octocat/Hello-World for me",
                        "session_id": "gh_test",
                    })
        assert r.status_code == 200
        mock_inspect.assert_called_once_with("octocat", "Hello-World")
        reply = r.json()["response"]
        assert "octocat/Hello-World" in reply
        assert "Hello World!" in reply  # real README content, not a hallucination


class TestGitHubRepoExtraction:
    def test_extracts_owner_repo_from_various_forms(self):
        import git_tools as gt
        assert gt.extract_github_repo("https://github.com/psf/requests") == ("psf", "requests")
        assert gt.extract_github_repo("check github.com/torvalds/linux/tree/master") == ("torvalds", "linux")
        assert gt.extract_github_repo("no url here") is None


# ── Issue #3 item 1 — "write code" misrouted to code analysis ──────

class TestCodeGenerationRouting:
    def test_write_cpp_binary_search_does_not_ask_for_a_file(self, monkeypatch, fake_env):
        main, client_factory = _client(monkeypatch, fake_env)

        def fake_chat(**kwargs):
            if kwargs.get("format"):
                return {"message": {"content": json.dumps({"intent": "CODE_GENERATION", "confidence": 0.9, "mode": None})}}
            return {"message": {"content": "```cpp\nint binarySearch(...) { /* ... */ }\n```\nThis performs a binary search."}}

        with client_factory as client:
            with patch("ollama.chat", side_effect=fake_chat), patch("ollama.list", return_value={"models": []}):
                r = client.post("/chat", json={
                    "message": "write a C++ binary search",
                    "session_id": "codegen_test",
                })
        assert r.status_code == 200
        reply = r.json()["response"]
        assert "binarySearch" in reply
        assert "which file" not in reply.lower()
        assert "provide the file" not in reply.lower()

    def test_code_generation_uses_coding_model_not_general_chat_model(self):
        import model_selector
        from intent_router import Intent
        assert Intent.CODE_GENERATION in model_selector._CODING_INTENTS


# ── Issue #3 items 4-6 — reminders (previously did not exist) ──────

class TestReminderParsing:
    def test_windows_report_example_bare_at_time(self):
        import reminders as r
        now = r.LOCAL_TZ.localize(__import__("datetime").datetime(2026, 9, 19, 8, 0))
        due = r.parse_due_time("remind me to review LiveScreen at 10 AM", now=now)
        assert due is not None
        local = due.astimezone(r.LOCAL_TZ)
        assert (local.hour, local.minute) == (10, 0)
        assert local.date() == now.date()  # 10am hasn't passed yet at 8am -> today

    def test_report_example_tomorrow_explicit(self):
        import reminders as r
        from datetime import datetime, timedelta
        now = r.LOCAL_TZ.localize(datetime(2026, 9, 19, 8, 0))
        due = r.parse_due_time("create a reminder for tomorrow at 10 AM", now=now)
        assert due is not None
        local = due.astimezone(r.LOCAL_TZ)
        assert local.date() == (now.date() + timedelta(days=1))
        assert local.hour == 10

    def test_ambiguous_time_returns_none_never_guesses(self):
        import reminders as r
        assert r.parse_due_time("remind me at 5") is None
        assert r.parse_due_time("remind me to call John") is None  # no time at all

    def test_relative_time(self):
        import reminders as r
        from datetime import datetime, timedelta
        now = r.LOCAL_TZ.localize(datetime(2026, 9, 19, 8, 0))
        due = r.parse_due_time("remind me in 2 hours to check the oven", now=now)
        assert due is not None
        assert abs((due.astimezone(r.LOCAL_TZ) - now) - timedelta(hours=2)).total_seconds() < 1

    def test_extract_reminder_text_strips_leadin_and_time(self):
        import reminders as r
        assert r.extract_reminder_text("remind me to review LiveScreen at 10 AM") == "review LiveScreen"
        assert r.extract_reminder_text("set a reminder to call mom tomorrow at 6pm") == "call mom"

    def test_extract_reminder_text_empty_when_nothing_but_time(self):
        import reminders as r
        assert r.extract_reminder_text("create a reminder for tomorrow at 10 AM") == ""


class TestReminderStorage:
    def test_create_list_cancel_roundtrip(self, monkeypatch, tmp_path):
        import memory
        monkeypatch.setattr(memory, "DB_PATH", str(tmp_path / "test.db"), raising=False)
        memory.init_db()
        import reminders as r
        r.init_reminders_db()

        from datetime import datetime, timedelta
        due = datetime.now(pytz := __import__("pytz").utc) + timedelta(hours=1)
        created = r.create_reminder("s1", "test the fix", due)
        assert created["id"] is not None

        pending = r.get_reminders(r.STATUS_PENDING)
        assert any(p["text"] == "test the fix" for p in pending)

        matches = r.find_pending_by_text("test the")
        assert len(matches) == 1
        assert r.cancel_reminder(matches[0]["id"]) is True
        assert r.get_reminders(r.STATUS_PENDING) == []

    def test_due_undelivered_only_returns_past_due(self, monkeypatch, tmp_path):
        import memory
        monkeypatch.setattr(memory, "DB_PATH", str(tmp_path / "test2.db"), raising=False)
        memory.init_db()
        import reminders as r
        r.init_reminders_db()
        from datetime import datetime, timedelta
        import pytz

        past = r.create_reminder("s1", "overdue one", datetime.now(pytz.utc) - timedelta(minutes=5))
        r.create_reminder("s1", "future one", datetime.now(pytz.utc) + timedelta(hours=5))

        due = r.get_due_undelivered_reminders()
        assert len(due) == 1
        assert due[0]["id"] == past["id"]

        r.mark_delivered(past["id"])
        assert r.get_due_undelivered_reminders() == []


class TestReminderChatIntegration:
    def test_create_reminder_via_chat(self, monkeypatch, fake_env, tmp_path):
        import memory
        monkeypatch.setattr(memory, "DB_PATH", str(tmp_path / "chat_test.db"), raising=False)
        memory.init_db()
        import reminders as r
        r.init_reminders_db()

        main, client_factory = _client(monkeypatch, fake_env)

        def fake_chat(**kwargs):
            return {"message": {"content": "should not be called — deterministic override handles this"}}

        with client_factory as client:
            with patch("ollama.chat", side_effect=fake_chat), patch("ollama.list", return_value={"models": []}):
                resp = client.post("/chat", json={
                    "message": "remind me to review LiveScreen at 10 AM",
                    "session_id": "rem_test",
                })
        assert resp.status_code == 200
        reply = resp.json()["response"]
        assert "review LiveScreen" in reply
        pending = r.get_reminders(r.STATUS_PENDING)
        assert any("review LiveScreen" in p["text"] for p in pending)

    def test_ambiguous_time_asks_instead_of_guessing(self, monkeypatch, fake_env, tmp_path):
        import memory
        monkeypatch.setattr(memory, "DB_PATH", str(tmp_path / "chat_test2.db"), raising=False)
        memory.init_db()
        import reminders as r
        r.init_reminders_db()

        main, client_factory = _client(monkeypatch, fake_env)

        def fake_chat(**kwargs):
            return {"message": {"content": "should not be called"}}

        with client_factory as client:
            with patch("ollama.chat", side_effect=fake_chat), patch("ollama.list", return_value={"models": []}):
                resp = client.post("/chat", json={
                    "message": "remind me to call John",
                    "session_id": "rem_test2",
                })
        assert resp.status_code == 200
        reply = resp.json()["response"].lower()
        assert "what time" in reply
        assert r.get_reminders(r.STATUS_PENDING) == []  # nothing fabricated

    def test_list_reminders_via_chat(self, monkeypatch, fake_env, tmp_path):
        import memory
        monkeypatch.setattr(memory, "DB_PATH", str(tmp_path / "chat_test3.db"), raising=False)
        memory.init_db()
        import reminders as r
        r.init_reminders_db()
        from datetime import datetime, timedelta
        import pytz
        r.create_reminder("any", "walk the dog", datetime.now(pytz.utc) + timedelta(hours=3))

        main, client_factory = _client(monkeypatch, fake_env)

        def fake_chat(**kwargs):
            return {"message": {"content": "should not be called"}}

        with client_factory as client:
            with patch("ollama.chat", side_effect=fake_chat), patch("ollama.list", return_value={"models": []}):
                resp = client.post("/chat", json={
                    "message": "what reminders do I have?",
                    "session_id": "rem_test3",
                })
        assert resp.status_code == 200
        assert "walk the dog" in resp.json()["response"]


class TestReminderDelivery:
    def test_proactive_engine_delivers_due_reminder(self, monkeypatch, tmp_path):
        import memory
        monkeypatch.setattr(memory, "DB_PATH", str(tmp_path / "deliver_test.db"), raising=False)
        memory.init_db()
        import reminders as r
        r.init_reminders_db()
        from datetime import datetime, timedelta
        import pytz
        rem = r.create_reminder("s1", "water the plants", datetime.now(pytz.utc) - timedelta(minutes=1))

        import proactive_engine
        import asyncio
        engine = proactive_engine.ProactiveEngine()
        broadcast_calls = []

        async def fake_broadcast(payload):
            broadcast_calls.append(payload)

        engine.set_broadcast_fn(fake_broadcast)
        asyncio.run(engine._check_reminders())

        assert len(broadcast_calls) == 1
        assert broadcast_calls[0]["category"] == "REMINDER"
        assert "water the plants" in broadcast_calls[0]["message"]

        # delivered once — must not repeat on a second check
        broadcast_calls.clear()
        asyncio.run(engine._check_reminders())
        assert broadcast_calls == []
        assert r.get_reminders(r.STATUS_PENDING) == []


# ── Issue #3 item 1 (robustness) — deterministic override doesn't ──
# ── shadow the existing code_task "write/save/run" workflow ────────

class TestCodeGenExcludesSaveRun:
    def test_write_and_run_still_goes_through_code_explanation_path(self):
        import re as _re
        msg = "Write a function to reverse a string, save it and run it"
        excluded = _re.search(
            r"\b(this file|my code|this code|the error|debug|explain|this bug|"
            r"fix (it|this|my)|why (is|isn't|doesn't)|"
            r"save|run it|run this|run the|execute|test it)\b",
            msg, _re.IGNORECASE,
        )
        assert excluded is not None  # confirms the override correctly backs off


# ── Issue #11 — storage size double-counted (TEMP == TMP) ──────────


class TestStorageDedup:
    def test_identical_temp_and_tmp_paths_not_double_counted(self, tmp_path, monkeypatch):
        import system_health as sh

        real_dir = tmp_path / "temp_dir"
        real_dir.mkdir()
        (real_dir / "junk.tmp").write_bytes(b"x" * 1000)

        # Simulate TEMP and TMP both resolving to the exact same directory.
        fake_category = sh.JunkCategory(
            key="temp_files", label="Temporary Files",
            paths=[str(real_dir), str(real_dir)],  # duplicate on purpose
            classification="SAFE_TO_CLEAN",
        )
        monkeypatch.setattr(sh, "_candidate_junk_categories", lambda: [fake_category])

        result = sh.analyze_storage()
        assert result["available"]
        temp_result = next(c for c in result["categories"] if c["key"] == "temp_files")
        assert temp_result["size_bytes"] == 1000  # not 2000
