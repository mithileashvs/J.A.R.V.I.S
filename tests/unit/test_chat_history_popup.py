"""
Targeted tests for the Chat History popup feature.

Scope, matching the task: previous-session listing must exclude the
current session, derive readable titles from real stored messages
(never hardcoded), respect the existing history watermark, and the
full-conversation read must stay exactly what /history already does.
No new storage; these tests exercise the existing sessions/
conversations tables through the new read-only helper only.
"""

import time
import pytest


@pytest.fixture
def jarvis_db_path(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "test_chat_history.db"))
    return str(tmp_path / "test_chat_history.db")


@pytest.fixture
def mem(jarvis_db_path, monkeypatch):
    import memory
    monkeypatch.setattr(memory, "DB_PATH", jarvis_db_path)
    memory.init_db()
    return memory


class TestListPreviousSessions:
    def test_current_session_is_excluded(self, mem):
        mem.save_message("session-a", "user", "teach me database topics")
        mem.save_message("session-b", "user", "analyze this repository")

        result = mem.list_previous_sessions(exclude_session_id="session-b")
        ids = [s["session_id"] for s in result]

        assert "session-a" in ids
        assert "session-b" not in ids, "current session must never appear in the popup"

    def test_no_exclusion_returns_everything_with_messages(self, mem):
        mem.save_message("session-a", "user", "hello")
        mem.save_message("session-b", "user", "hi there")
        result = mem.list_previous_sessions(exclude_session_id=None)
        assert {s["session_id"] for s in result} == {"session-a", "session-b"}

    def test_sessions_with_no_messages_are_not_listed(self, mem):
        """create_session alone (no message) must not produce a phantom
        entry in the popup."""
        mem.create_session("empty-session")
        mem.save_message("session-a", "user", "hello")
        result = mem.list_previous_sessions(exclude_session_id=None)
        ids = [s["session_id"] for s in result]
        assert "empty-session" not in ids
        assert "session-a" in ids

    def test_title_is_derived_from_first_user_message_not_hardcoded(self, mem):
        mem.save_message("session-a", "user", "Teach me database indexing topics please")
        mem.save_message("session-a", "assistant", "Certainly, Sir.")
        result = mem.list_previous_sessions(exclude_session_id=None)
        assert result[0]["title"].startswith("Teach me database indexing")
        assert result[0]["title"] != "JARVIS Session"

    def test_long_first_message_is_truncated_for_the_list_label(self, mem):
        long_msg = "explain " + ("x" * 100)
        mem.save_message("session-a", "user", long_msg)
        result = mem.list_previous_sessions(exclude_session_id=None)
        assert len(result[0]["title"]) <= mem._TITLE_MAX_LEN + 1  # + ellipsis char
        assert result[0]["title"].endswith("…")

    def test_assistant_only_session_falls_back_to_placeholder_title(self, mem):
        """Defensive case: a session with only a system/assistant message
        (no user text yet) must not crash title derivation."""
        mem.save_message("session-a", "assistant", "JARVIS online.")
        result = mem.list_previous_sessions(exclude_session_id=None)
        assert result[0]["title"] == "JARVIS Session"

    def test_ordering_is_most_recently_updated_first(self, mem):
        mem.save_message("session-old", "user", "first one")
        time.sleep(0.01)
        mem.save_message("session-new", "user", "second one")
        result = mem.list_previous_sessions(exclude_session_id=None)
        assert result[0]["session_id"] == "session-new"

    def test_history_watermark_hides_cleared_sessions_from_the_popup(self, mem):
        """A session entirely cleared via the existing clear-chat
        watermark must not reappear in the popup either."""
        mem.save_message("session-a", "user", "before clearing")
        mem.set_history_watermark()
        time.sleep(0.01)
        result = mem.list_previous_sessions(exclude_session_id=None)
        assert result == []

    def test_watermark_still_shows_messages_sent_after_it(self, mem):
        mem.save_message("session-a", "user", "before clearing")
        mem.set_history_watermark()
        time.sleep(0.01)
        mem.save_message("session-a", "user", "after clearing")
        result = mem.list_previous_sessions(exclude_session_id=None)
        assert len(result) == 1
        assert result[0]["session_id"] == "session-a"

    def test_message_count_reflects_watermark_not_raw_total(self, mem):
        mem.save_message("session-a", "user", "one")
        mem.save_message("session-a", "assistant", "two")
        mem.set_history_watermark()
        time.sleep(0.01)
        mem.save_message("session-a", "user", "three")
        result = mem.list_previous_sessions(exclude_session_id=None)
        assert result[0]["message_count"] == 1

    def test_limit_is_respected(self, mem):
        for i in range(5):
            mem.save_message(f"session-{i}", "user", f"message {i}")
            time.sleep(0.005)
        result = mem.list_previous_sessions(exclude_session_id=None, limit=3)
        assert len(result) == 3

    def test_no_duplicate_storage_is_created(self, mem):
        """This feature must read existing tables only."""
        import sqlite3
        mem.save_message("session-a", "user", "hello")
        conn = mem.get_connection()
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
        conn.close()
        # sqlite_sequence is SQLite's own AUTOINCREMENT bookkeeping
        # table, not application storage — exclude it from the check.
        tables.discard("sqlite_sequence")
        assert tables == {"conversations", "sessions", "system_events", "meta", "notes"}


class TestSessionsPreviousEndpoint:
    def _client(self, monkeypatch, jarvis_db_path):
        import main
        import memory
        monkeypatch.setattr(memory, "DB_PATH", jarvis_db_path)
        memory.init_db()
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient
        return TestClient(main.app)

    def test_endpoint_excludes_current_session(self, monkeypatch, jarvis_db_path):
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            client.post("/chat", json={"message": "irrelevant"}) if False else None
            from memory import save_message
            save_message("current-sess", "user", "current conversation")
            save_message("old-sess", "user", "an older conversation")

            resp = client.get("/sessions/previous", params={"exclude_session_id": "current-sess"})
            assert resp.status_code == 200
            ids = [s["session_id"] for s in resp.json()["sessions"]]
            assert "old-sess" in ids
            assert "current-sess" not in ids

    def test_endpoint_returns_real_titles_not_placeholder(self, monkeypatch, jarvis_db_path):
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            from memory import save_message
            save_message("s1", "user", "Push Study Guard to GitHub")
            resp = client.get("/sessions/previous")
            body = resp.json()["sessions"][0]
            assert body["title"] == "Push Study Guard to GitHub"

    def test_endpoint_handles_empty_history(self, monkeypatch, jarvis_db_path):
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            resp = client.get("/sessions/previous")
            assert resp.status_code == 200
            assert resp.json()["sessions"] == []


class TestFullConversationReadUnchanged:
    """The popup's 'open a previous conversation' view reuses /history
    exactly as-is — no new endpoint, no new shape."""

    def test_history_endpoint_still_returns_full_transcript(self, monkeypatch, jarvis_db_path):
        import main
        import memory
        monkeypatch.setattr(memory, "DB_PATH", jarvis_db_path)
        memory.init_db()
        from memory import save_message
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient

        save_message("s1", "user", "hello")
        save_message("s1", "assistant", "Good day, Sir.")

        with TestClient(main.app) as client:
            resp = client.get("/history", params={"session_id": "s1"})
        body = resp.json()
        assert body["count"] == 2
        assert body["messages"][0]["role"] == "user"
        assert body["messages"][1]["role"] == "assistant"


class TestClearScopedToOneSession:
    """/sessions/clear must delete only the requested session's own
    rows, and must NOT set any global watermark that would hide other
    sessions from Chat History. This behavior replaced an earlier
    global-watermark approach that broke the requirement that clearing
    or restarting must never clear Chat History."""

    def _client(self, monkeypatch, jarvis_db_path):
        import main
        import memory
        monkeypatch.setattr(memory, "DB_PATH", jarvis_db_path)
        memory.init_db()
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient
        return TestClient(main.app)

    def test_clearing_one_session_does_not_hide_other_sessions(self, monkeypatch, jarvis_db_path):
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            from memory import save_message
            save_message("old-session", "user", "Teach Database Topics")
            save_message("current-session", "user", "current thing")

            resp = client.post("/sessions/clear", json={"session_id": "current-session"})
            assert resp.status_code == 200
            assert resp.json() == {"status": "cleared", "session_id": "current-session"}

            # old-session must still be visible in Chat History — clearing
            # the CURRENT conversation must never clear stored history.
            previous = client.get(
                "/sessions/previous", params={"exclude_session_id": "current-session"}
            ).json()["sessions"]
            ids = [s["session_id"] for s in previous]
            assert "old-session" in ids

    def test_cleared_session_itself_has_no_messages_left(self, monkeypatch, jarvis_db_path):
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            from memory import save_message, get_history
            save_message("s1", "user", "hello")
            client.post("/sessions/clear", json={"session_id": "s1"})
            assert get_history("s1") == []

    def test_no_watermark_field_in_response(self, monkeypatch, jarvis_db_path):
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            body = client.post("/sessions/clear", json={"session_id": "s1"}).json()
            assert "watermark" not in body


class TestChatHistoryReflectsSessionChanges:
    """Items 4/5 of the session-lifecycle spec: the current active
    session must never appear as historical, and starting a new
    conversation must make the old one appear in Chat History on the
    very next fetch — no restart, no polling required, since the popup
    already refetches fresh every time it opens (frontend/app.js
    ChatHistory.openPopup -> showList -> _fetchSessions)."""

    def _client(self, monkeypatch, jarvis_db_path):
        import main
        import memory
        monkeypatch.setattr(memory, "DB_PATH", jarvis_db_path)
        memory.init_db()
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient
        return TestClient(main.app)

    def test_active_conversation_is_never_listed_as_historical(self, monkeypatch, jarvis_db_path):
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            from memory import save_message
            save_message("current", "user", "Teach Database Topics")
            resp = client.get("/sessions/previous", params={"exclude_session_id": "current"})
            assert resp.json()["sessions"] == []

    def test_starting_a_new_session_immediately_exposes_the_old_one(self, monkeypatch, jarvis_db_path):
        """Simulates: user was on session A, starts session B (e.g. via
        Clear or a fresh page load) — without any restart, the very
        next popup fetch (now excluding B instead of A) must show A."""
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            from memory import save_message
            save_message("session-a", "user", "Teach Database Topics")

            # While A is still current, it must not appear as history.
            resp_a = client.get("/sessions/previous", params={"exclude_session_id": "session-a"})
            assert resp_a.json()["sessions"] == []

            # New conversation starts: B becomes current, no restart.
            save_message("session-b", "user", "Analyze Repository")
            resp_b = client.get("/sessions/previous", params={"exclude_session_id": "session-b"})
            ids = [s["session_id"] for s in resp_b.json()["sessions"]]
            assert "session-a" in ids, "old session must appear as history without a restart"
            assert "session-b" not in ids

    def test_restart_does_not_erase_chat_history(self, monkeypatch, jarvis_db_path):
        """Full spec sequence #7: before restart there's a current
        conversation; after 'restart' (a brand-new sessionId, exactly
        what generateSessionId() does on page load) it must still be
        listed as history — restart must never look like a clear."""
        client = self._client(monkeypatch, jarvis_db_path)
        with client:
            from memory import save_message
            save_message("test-conversation", "user", "Test Conversation content")

            # Simulate restart: frontend mints a brand new session id
            # and never calls /sessions/clear for the old one.
            new_session_after_restart = "sess-after-restart"

            resp = client.get(
                "/sessions/previous",
                params={"exclude_session_id": new_session_after_restart},
            )
            ids = [s["session_id"] for s in resp.json()["sessions"]]
            assert "test-conversation" in ids, "restart must not remove stored conversations from Chat History"
