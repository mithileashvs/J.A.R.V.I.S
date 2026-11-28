"""
Regression test for a bug found during the voice-pipeline audit,
unrelated to the voice pipeline itself but discovered while tracing
main.py's CODE_EXPLANATION branch (the same branch the audit's Phase 9
intent-routing checks walked through).

## The bug

main.py's CODE_EXPLANATION handler (_handle_phase3_intent) calls
    workflow_engine.create_workflow("code_task", ...)
whenever the user's message matches _save_run_words ("save", "run it",
"run this", "run the", "execute", "test it") and no existing target
file was found — e.g. "write a function to reverse a string, save it
and run it".

code_task.py (which defines and registers the "code_task"
WorkflowKindSpec) lives at the repo ROOT, next to main.py — but
workflows/__init__.py (which main.py actually imports at startup:
"import workflows  # noqa: F401 — registers workflow kinds as a side
effect") never imported it. Every OTHER workflow module in that
package was imported via "from . import <name>", which only works for
modules that live inside workflows/ itself. code_task was simply
missing.

Effect: workflow_engine.create_workflow("code_task", ...) raised a
bare ValueError ("No workflow kind registered for 'code_task'").
_handle_phase3_intent (the function main.py's /chat handler calls for
this intent) wraps its entire body in its own try/except Exception, so
that ValueError did NOT propagate as a raw 500 — it was caught there,
logged, and turned into the generic reply "I ran into trouble working
on that, Sir — my apologies." (Corrected after actually running the
request against the unfixed code — see this file's own test docstring
below for how that was verified; my first pass at this had incorrectly
assumed no exception handler existed at all.) So the real, user-facing
symptom was quieter than a crash but still a genuine functional gap:
ANY "write X, save it, run it"-shaped request — voice or typed —
silently failed to do anything, every time, with no indication of
why.

Reproduced live before the fix (see the audit's written report):
    workflow_engine.available_kinds() ==
        ['dev_env_prep', 'exam_prep', 'hackathon_project',
         'project_review', 'study_session']   # "code_task" absent
    create_workflow("code_task", ...) raised:
        ValueError: No workflow kind registered for 'code_task'.

## The fix

workflows/__init__.py now does an absolute `import code_task` (with
its parent directory added to sys.path) instead of a relative
`from . import code_task`, since code_task.py is not actually a
submodule of the workflows package. A stray, duplicate __init__.py
that had been sitting at the repo root (registering code_task via a
different, accidental mechanism that only worked for certain
invocation styles and which also broke plain `pytest <file>`
collection) was also removed, so there is now exactly one place workflow
kinds get registered.

Same isolation pattern as test_model_routing.py: fake_env supplies the
LiveKit env vars config.py needs at import time; ollama.chat is
monkeypatched everywhere, no live Ollama server required.

Run with: pytest test_code_task_registration.py -v
"""

from unittest.mock import patch

import pytest


@pytest.fixture
def jarvis_db_path(monkeypatch, tmp_path):
    db_path = str(tmp_path / "test_jarvis_code_task.db")
    monkeypatch.setenv("JARVIS_DB_PATH", db_path)
    return db_path


@pytest.fixture
def fake_env(monkeypatch):
    monkeypatch.setenv("JARVIS_TEXT_MODEL", "llama3.1:8b")
    monkeypatch.setenv("JARVIS_CODING_MODEL", "qwen2.5-coder:7b")
    monkeypatch.setenv("JARVIS_VISION_MODEL", "llama3.2-vision:latest")


class TestCodeTaskWorkflowRegistration:
    """Unit-level: the registration itself, independent of /chat."""

    def test_code_task_kind_is_registered_on_import(self):
        import workflow_engine
        import workflows  # noqa: F401 -- the real import main.py performs

        assert "code_task" in workflow_engine.workflow_engine.available_kinds(), (
            "workflows/__init__.py must register the 'code_task' kind — "
            "code_task.py lives at the repo root and needs an absolute "
            "import, not 'from . import code_task'."
        )

    def test_create_workflow_code_task_no_longer_raises(self):
        import workflow_engine
        import workflows  # noqa: F401

        # Must not raise ValueError("No workflow kind registered for 'code_task'").
        wf = workflow_engine.workflow_engine.create_workflow(
            "code_task",
            user_request="Write a function to reverse a string, save it and run it",
            goal="Generate, save, and run code",
        )
        assert wf.kind == "code_task"


class TestChatIntegrationCodeTask:
    """End-to-end: the exact /chat path that used to 500."""

    def _client(self, monkeypatch, fake_env, jarvis_db_path):
        import main
        from memory import init_db
        init_db()
        monkeypatch.setattr(main, "start_agent", lambda: None)
        monkeypatch.setattr(main, "stop_agent", lambda: None)
        from fastapi.testclient import TestClient
        return TestClient(main.app)

    def test_save_and_run_request_does_not_500(self, monkeypatch, fake_env, jarvis_db_path):
        """
        This exact message shape ("... save it and run it") is what
        triggered the bug: CODE_EXPLANATION intent, no existing target
        file, and a _save_run_words match routes into
        create_workflow("code_task", ...).

        CORRECTED understanding (verified by actually running this
        against the unfixed workflows/__init__.py before writing this
        assertion — a plain status_code==200 check does NOT catch this
        bug): _handle_phase3_intent wraps its entire body in its own
        try/except Exception, so the ValueError from the missing
        registration was already being caught there rather than
        propagating as a raw 500. The real, user-visible symptom was
        milder but still broken: JARVIS silently swallowed the request
        and replied with the generic apology
        "I ran into trouble working on that, Sir — my apologies."
        instead of ever generating/saving/running anything. This
        assertion checks for that generic-failure text specifically,
        which the unfixed code reliably produces, and additionally
        checks for the workflow's own real permission-request language
        (from the fixed apply_fix/code_task path), so the test would
        fail either if the bug regressed, or if some unrelated change
        broke this flow in a different way.
        """
        client = self._client(monkeypatch, fake_env, jarvis_db_path)

        def fake_chat(**kwargs):
            if kwargs.get("format"):
                return {"message": {"content": '{"intent": "CODE_EXPLANATION", "confidence": 0.7, "mode": null}'}}
            return {"message": {"content": "```python\ndef reverse(s):\n    return s[::-1]\n```"}}

        with patch("ollama.chat", side_effect=fake_chat), \
             patch("ollama.list", return_value={"models": []}), \
             patch("debug_mode.guess_target_file", return_value=None):
            with client:
                resp = client.post(
                    "/chat",
                    json={"message": "Write a function to reverse a string, save it and run it"},
                )

        assert resp.status_code == 200
        body = resp.json()["response"]
        assert "ran into trouble" not in body.lower(), (
            f"Got the generic swallowed-exception apology instead of a real "
            f"workflow response — 'code_task' is not registered again. Response was: {body!r}"
        )
        assert "go-ahead" in body.lower() or "permission" in body.lower(), (
            f"Expected the code_task workflow's real CONFIRM-tier request "
            f"language (it should ask to run the generated code), got: {body!r}"
        )


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
