"""
Unit and integration tests for P2 Phase 1: Developer Assistant Upgrade.
Covers:
1. Safe code modification (unified diff, timestamped backup, post-verification).
2. Automatic rollback on syntax errors and manual rollback via rollback_fix.
3. Multi-turn diagnostic context persistence and follow-up inquiry handling.
4. Project review workflow with real linter availability inspection and security analysis.
"""

import os
import tempfile
import pytest
import workflows
from app.tools.file_ops import apply_fix, build_diff_preview, rollback_fix
from app.assistants import developer_assistant
from app.automation.workflow_engine import workflow_engine, WorkflowStatus


class TestP2SafeCodeModification:
    def test_diff_preview(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".py") as tmp:
            tmp.write("def calculate(a, b):\n    return a + b\n")
            tmp_path = tmp.name

        try:
            new_code = "def calculate(a, b):\n    # add validation\n    return a + b\n"
            diff = build_diff_preview(tmp_path, new_code)
            assert f"--- {tmp_path} (current)" in diff
            assert f"+++ {tmp_path} (proposed)" in diff
            assert "+    # add validation" in diff
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_apply_fix_creates_backup_and_modifies(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".py") as tmp:
            tmp.write("x = 10\n")
            tmp_path = tmp.name

        try:
            new_content = "x = 20\n"
            result = apply_fix(tmp_path, new_content, description="Update value")
            assert result.file_path == tmp_path
            assert os.path.exists(result.backup_path)
            assert result.rolled_back is False

            # Verify backup contains old content
            with open(result.backup_path, "r", encoding="utf-8") as f:
                assert f.read() == "x = 10\n"

            # Verify file contains new content
            with open(tmp_path, "r", encoding="utf-8") as f:
                assert f.read() == "x = 20\n"
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            if 'result' in locals() and os.path.exists(result.backup_path):
                os.remove(result.backup_path)

    def test_auto_rollback_on_syntax_error(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".py") as tmp:
            tmp.write("def valid_function():\n    return 42\n")
            tmp_path = tmp.name

        try:
            # Broken syntax
            invalid_content = "def broken_syntax(:\n    return\n"
            result = apply_fix(tmp_path, invalid_content, description="Broken edit", auto_rollback=True)
            
            assert result.rolled_back is True
            assert "Automatic rollback triggered" in (result.rollback_reason or "")
            assert os.path.exists(result.backup_path)

            # Target file MUST have been restored to valid code!
            with open(tmp_path, "r", encoding="utf-8") as f:
                restored = f.read()
                assert "def valid_function():" in restored
                assert "broken_syntax" not in restored
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            if 'result' in locals() and os.path.exists(result.backup_path):
                os.remove(result.backup_path)

    def test_manual_rollback(self):
        with tempfile.NamedTemporaryFile("w", delete=False, suffix=".py") as tmp:
            tmp.write("version = 1.0\n")
            tmp_path = tmp.name

        try:
            # 1. Apply valid change
            res1 = apply_fix(tmp_path, "version = 2.0\n", description="Bump version", auto_rollback=True)
            assert res1.rolled_back is False
            
            with open(tmp_path, "r") as f:
                assert f.read() == "version = 2.0\n"

            # 2. Rollback
            rb_res = rollback_fix(tmp_path, res1.backup_path)
            assert rb_res["status"] == "ok"
            assert "Successfully rolled back" in rb_res["message"]

            with open(tmp_path, "r") as f:
                assert f.read() == "version = 1.0\n"
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            if 'res1' in locals() and os.path.exists(res1.backup_path):
                os.remove(res1.backup_path)


class TestP2DiagnosticContextPersistence:
    def test_diagnostic_context_storage_and_followup(self):
        sid = "dev-session-test-123"

        class FakeDiagnosis:
            diagnosis = "Zero division in evaluator.py"
            root_cause = "Zero divisor when true_positives + false_positives == 0"
            evidence = "calculate_metrics() called with (0, 0, 10)"
            recommended_fix = "Add guard: if tp + fp == 0: return 0.0"
            next_step = "Re-run pytest tests/test_metrics.py"

        diag = FakeDiagnosis()
        developer_assistant.store_session_investigation(
            session_id=sid,
            diagnosis=diag,
            target_file="evaluator.py",
            user_query="debug evaluator.py",
        )

        assert developer_assistant.get_session_investigation(sid) is not None

        # 1. Query root cause
        assert developer_assistant.is_investigation_followup("What is the likely cause?")
        ans_cause = developer_assistant.answer_investigation_followup(sid, "What is the likely cause?")
        assert "Zero divisor when true_positives + false_positives == 0" in ans_cause
        assert "evaluator.py" in ans_cause

        # 2. Query recommended fix
        assert developer_assistant.is_investigation_followup("How do I fix it?")
        ans_fix = developer_assistant.answer_investigation_followup(sid, "How do I fix it?")
        assert "Add guard" in ans_fix
        assert "Re-run pytest" in ans_fix

        # 3. Query evidence
        assert developer_assistant.is_investigation_followup("Show me the evidence")
        ans_ev = developer_assistant.answer_investigation_followup(sid, "Show me the evidence")
        assert "calculate_metrics() called with (0, 0, 10)" in ans_ev

        # 4. Clear context
        developer_assistant.clear_session_investigation(sid)
        assert developer_assistant.get_session_investigation(sid) is None


class TestP2ProjectReviewWorkflow:
    @pytest.mark.asyncio
    async def test_project_review_workflow_execution(self):
        wf = workflow_engine.create_workflow(
            kind="project_review",
            user_request="Review current project",
            goal="Comprehensive project review",
            project_path=os.path.abspath("."),
            session_id="review-session-test",
        )

        result = await workflow_engine.run(wf.id)
        assert result.status == WorkflowStatus.COMPLETED
        report = result.steps[-1].result or result.to_report()

        assert "PROJECT HEALTH REPORT" in report
        assert "Overall Status:" in report
        assert "Toolchain Note:" in report or "pyflakes" in report.lower()
