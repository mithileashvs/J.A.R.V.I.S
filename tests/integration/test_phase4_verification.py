"""
Phase 4: Workflow Reliability & Artifact Handling Verification Tests
"""

import os
import pytest
from unittest.mock import patch, MagicMock

import workflows  # registers workflow kinds on workflow_engine
from workflow_engine import workflow_engine as we, WorkflowStatus
import system_health as sh
import code_analysis as ca


class TestPhase4WorkflowReliability:
    def test_workflow_cancellation_marks_status_cancelled(self):
        wf = we.create_workflow(
            "study_session",
            user_request="teach me algorithms",
            goal="test",
            session_id="test_wf_cancel",
            topic="algorithms",
            rounds=1,
            include_teach=False,
            level="BEGINNER",
        )
        assert wf.status == WorkflowStatus.CREATED

        # Cancelling an inactive/waiting workflow directly transitions it to CANCELLED
        we.cancel(wf.id)
        refreshed = we.get(wf.id)
        assert refreshed.status == WorkflowStatus.CANCELLED
        assert refreshed.cancel_requested is True
        assert refreshed.stopped_reason == "Cancelled."

    def test_workflow_cancellation_is_idempotent(self):
        wf = we.create_workflow(
            "study_session",
            user_request="teach me graphs",
            goal="test",
            session_id="test_wf_idem",
            topic="graphs",
            rounds=1,
            include_teach=False,
            level="BEGINNER",
        )
        assert we.cancel(wf.id) is True
        assert we.cancel(wf.id) is True  # Idempotent second call
        assert we.get(wf.id).status == WorkflowStatus.CANCELLED


class TestPhase4ArtifactAndDocumentHandling:
    def test_pdf_analysis_gracefully_handles_nonexistent_or_corrupt_files(self):
        with pytest.raises(Exception):
            ca._analyze_pdf("nonexistent_file_path_12345.pdf")

    def test_clean_junk_defaults_to_dry_run(self, monkeypatch):
        # clean_junk must never perform actual deletion when dry_run=True (default)
        mock_cats = [
            {
                "key": "user_temp",
                "label": "Temp",
                "paths": ["C:\\fake_temp"],
                "size_bytes": 1024,
                "classification": "SAFE_TO_CLEAN",
                "file_count": 5,
            }
        ]
        with patch.object(sh, "analyze_storage", return_value={"available": True, "categories": mock_cats}):
            res = sh.clean_junk(["user_temp"])
            assert res.get("dry_run") is True
            assert "categories" in res
            assert res.get("total_bytes") == 1024


class TestPhase4DefenderTruthfulness:
    def test_defender_status_does_not_invent_fake_percentages(self):
        state = sh.get_scan_state()
        assert "progress_percent" not in state
        assert "state" in state
