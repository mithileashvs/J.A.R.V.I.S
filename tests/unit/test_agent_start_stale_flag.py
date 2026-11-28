"""
Regression test for the stale agent_status["running"] bug found while
tracing a real captured startup log where agent.py's worker process
crashed (missing Piper voice model, deliberately re-raised) right
after start_agent() had already set agent_status["running"] = True.

That flag was never corrected on an unsupervised crash -- only
/status's handler (as a side effect of being polled) or stop_agent()
touched it afterward. /agent/start read the flag directly instead of
checking the live process, so calling it right after a crash (without
an intervening /status poll) incorrectly returned "already_running"
and refused to actually restart anything.
"""
import sys, os, tempfile
def _find_workspace():
    cur = os.path.dirname(os.path.abspath(__file__))
    while cur and cur != os.path.dirname(cur):
        if os.path.isfile(os.path.join(cur, "startup.bat")):
            return cur
        cur = os.path.dirname(cur)
    return os.path.dirname(os.path.abspath(__file__))

_WORKSPACE_DIR = _find_workspace()
if _WORKSPACE_DIR not in sys.path:
    sys.path.insert(0, _WORKSPACE_DIR)
os.environ["JARVIS_DB_PATH"] = os.path.join(tempfile.gettempdir(), "test_agent_start.db")

from unittest.mock import patch, MagicMock
import asyncio

import main
import app.voice.agent_process as agent_mod
from app.api.voice_rest import start_agent_endpoint
from memory import init_db
init_db()


def run(coro):
    return asyncio.run(coro)


def test_start_agent_endpoint_restarts_after_unpolled_crash():
    # Simulate exactly what the real log showed: start_agent() ran,
    # flag is True, but the child has since died and nothing has
    # called /status to correct the flag yet.
    fake_dead_process = MagicMock()
    fake_dead_process.poll.return_value = 1  # non-None => process exited
    agent_mod.agent_process = fake_dead_process
    agent_mod.agent_status["running"] = True  # stale — set at spawn time, never corrected
    agent_mod.agent_status["pid"] = 12345

    with patch.object(agent_mod, "start_agent") as mock_start:
        def fake_start():
            agent_mod.agent_status["pid"] = 99999
        mock_start.side_effect = fake_start
        result = run(start_agent_endpoint())

    assert result["status"] == "started", (
        f"Expected a real restart attempt despite the stale 'running' flag, got: {result}"
    )
    assert mock_start.called, "start_agent() must actually be invoked when the process is dead"
    print("PASS: /agent/start correctly restarts despite a stale cached running=True")


def test_start_agent_endpoint_refuses_when_actually_alive():
    fake_alive_process = MagicMock()
    fake_alive_process.poll.return_value = None  # still running
    agent_mod.agent_process = fake_alive_process
    agent_mod.agent_status["running"] = False  # even if stale in the other direction
    agent_mod.agent_status["pid"] = 55555

    with patch.object(agent_mod, "start_agent") as mock_start:
        result = run(start_agent_endpoint())

    assert result["status"] == "already_running"
    assert not mock_start.called, "must not spawn a second process when one is genuinely alive"
    print("PASS: /agent/start correctly refuses when the process is genuinely still alive")


if __name__ == "__main__":
    test_start_agent_endpoint_restarts_after_unpolled_crash()
    test_start_agent_endpoint_refuses_when_actually_alive()
    print("\nALL TESTS PASSED")
