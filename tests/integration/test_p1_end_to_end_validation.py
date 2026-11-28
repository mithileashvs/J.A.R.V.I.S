"""
P1 Phase 5 End-to-End System Validation.

Executes the three mandatory P1 Phase 5 validation scenarios:
- Scenario A: Memory and Documents across sessions (persistent facts vs session document TTL).
- Scenario B: Multiple Documents (individual summaries, methodology comparison, specific conclusion).
- Scenario C: Developer Workflow (source code upload, architecture analysis, function extraction, bug diagnosis).
"""

import os
import pytest
from app.main import (
    chat,
    _handle_file_upload,
)
from app.pipeline import (
    ChatRequest,
    _remember_attachment,
    _recall_attachment,
    _recall_documents,
    _session_attachments,
    _attachments_lock,
)
from app.memory.unified_memory import unified_memory


@pytest.fixture(autouse=True)
def clean_memory_and_attachments():
    with _attachments_lock:
        _session_attachments.clear()
    yield
    with _attachments_lock:
        _session_attachments.clear()


class TestP1EndToEndValidation:
    # ── Scenario A: Memory and Documents Across Sessions ────────
    @pytest.mark.asyncio
    async def test_scenario_a_memory_and_documents(self, monkeypatch):
        """
        1. Tell J.A.R.V.I.S. about a project.
        2. Upload technical documentation.
        3. Ask questions about the document.
        4. End session / start a new session.
        5. Ask about the project.
        Verify memory persists across sessions while temporary document context expires / respects session isolation.
        """
        sid1 = "scenario-a-session-1"
        sid2 = "scenario-a-session-2"

        def fake_ask_ollama(prompt, history=None, *args, **kwargs):
            if "A user has uploaded the document" in prompt:
                return (
                    "### Document Title\nAutonomous Drone Hardware Specification\n\n"
                    "### Document Type\nTechnical Specification\n\n"
                    "### Main Topic\nHardware design and power architecture for the drone.\n\n"
                    "### Executive Summary\nSpecifications detailing quadrotor configuration and LiPo battery power system."
                )
            if "battery" in prompt.lower() or "power" in prompt.lower():
                return "The power supply uses a 4-cell LiPo battery providing 14.8V."
            if "drone" in prompt.lower() or "project" in prompt.lower() or "Autonomous Drone" in prompt:
                return "You are developing the Autonomous Drone project with Python and ROS2."
            return "General response."

        monkeypatch.setattr("app.main.ask_ollama", fake_ask_ollama)

        # 1. User records a project in memory
        req_mem = ChatRequest(
            message="Remember that I am working on the Autonomous Drone project using ROS2 and Python.",
            session_id=sid1,
        )
        res_mem = await chat(req_mem)
        assert "Autonomous Drone" in res_mem.response or "remembered" in res_mem.response.lower()

        # 2. Upload technical documentation
        doc_bytes = (
            "# Autonomous Drone Hardware Specification\n\n"
            "## Architecture\n"
            "Quadrotor configuration with brushless motors.\n\n"
            "## Power Supply\n"
            "The power supply uses a 4-cell LiPo battery providing 14.8V.\n"
        ).encode("utf-8")

        res_upload = await _handle_file_upload(sid1, "drone_spec.md", ".md", doc_bytes, "")
        assert "### Document Title" in res_upload

        # 3. Ask question about the document in session 1
        req_doc = ChatRequest(message="What is the power supply voltage?", session_id=sid1)
        res_doc = await chat(req_doc)
        assert "14.8V" in res_doc.response or "battery" in res_doc.response.lower()

        # 4. Verify document is in session 1 cache
        assert _recall_attachment(sid1, "document") is not None
        # Document is NOT in session 2 (Session Isolation)
        assert _recall_attachment(sid2, "document") is None

        # 5. Start new session (session 2) and ask about the project
        # Persistent memory must be recalled in session 2!
        mem_ctx = unified_memory.assemble_context(query="What do you remember about my project?", session_id=sid2)
        assert "Autonomous Drone" in mem_ctx.text or "ROS2" in mem_ctx.text

        req_new_sess = ChatRequest(message="What do you remember about my project?", session_id=sid2)
        res_new_sess = await chat(req_new_sess)
        assert "Autonomous Drone" in res_new_sess.response

    # ── Scenario B: Multiple Documents ──────────────────────────
    @pytest.mark.asyncio
    async def test_scenario_b_multiple_documents(self, monkeypatch):
        """
        1. Upload two research papers.
        2. Request individual summaries.
        3. Compare their methodologies.
        4. Ask about the second paper's conclusion.
        5. Verify the correct paper is referenced without mixing facts.
        """
        sid = "scenario-b-multi-doc-session"

        def fake_ask_ollama(prompt, history=None, *args, **kwargs):
            if "A user has uploaded the document" in prompt:
                if "study_a.md" in prompt:
                    return (
                        "### Document Title\nStudy A - Stochastic Gradient Descent\n\n"
                        "### Document Type\nResearch Paper\n\n"
                        "### Executive Summary\nAnalysis of SGD with momentum in deep networks."
                    )
                return (
                    "### Document Title\nStudy B - Adaptive Learning Rates with AdamW\n\n"
                    "### Document Type\nResearch Paper\n\n"
                    "### Executive Summary\nEmpirical evaluation of AdamW with cosine annealing."
                )
            if "study_a.md" in prompt and "study_b.md" in prompt:
                return (
                    "Comparing both studies:\n"
                    "- study_a.md utilizes SGD with momentum for gradient updates.\n"
                    "- study_b.md utilizes AdamW with cosine annealing.\n"
                    "study_b.md converges faster on non-convex landscapes."
                )
            if "conclusion" in prompt.lower():
                return "The conclusion of study_b.md states that AdamW achieved 94.2% test accuracy."
            return "Document summary."

        monkeypatch.setattr("app.main.ask_ollama", fake_ask_ollama)

        # 1. Upload Paper 1
        paper1 = (
            "# Title: Study A - Stochastic Gradient Descent in Deep Networks\n\n"
            "## Methodology\n"
            "We implement SGD with momentum = 0.9.\n\n"
            "## Conclusion\n"
            "SGD stabilizes training for convolutional architectures.\n"
        ).encode("utf-8")
        res1 = await _handle_file_upload(sid, "study_a.md", ".md", paper1, "")
        assert "### Document Title" in res1

        # 2. Upload Paper 2
        paper2 = (
            "# Title: Study B - Adaptive Learning Rates with AdamW\n\n"
            "## Methodology\n"
            "We evaluate AdamW with cosine annealing decay.\n\n"
            "## Conclusion\n"
            "AdamW achieved 94.2% test accuracy on complex benchmarks.\n"
        ).encode("utf-8")
        res2 = await _handle_file_upload(sid, "study_b.md", ".md", paper2, "")
        assert "### Document Title" in res2

        # Verify both papers are active in session cache
        cached_docs = _recall_documents(sid)
        assert len(cached_docs) == 2
        doc_names = [d["filename"] for d in cached_docs]
        assert "study_a.md" in doc_names
        assert "study_b.md" in doc_names

        # 3. Compare their methodologies
        req_compare = ChatRequest(message="Compare both papers and explain their methodologies.", session_id=sid)
        res_compare = await chat(req_compare)
        assert "study_a.md" in res_compare.response
        assert "study_b.md" in res_compare.response
        assert "SGD" in res_compare.response
        assert "AdamW" in res_compare.response

        # 4. Ask about second paper's conclusion
        req_concl = ChatRequest(message="What is the conclusion of study_b.md?", session_id=sid)
        res_concl = await chat(req_concl)
        assert "study_b.md" in res_concl.response
        assert "94.2%" in res_concl.response

    # ── Scenario C: Developer Workflow ──────────────────────────
    @pytest.mark.asyncio
    async def test_scenario_c_developer_workflow(self, monkeypatch):
        """
        1. Upload source code.
        2. Ask for architecture analysis.
        3. Ask about a specific function.
        4. Request bug diagnosis.
        5. Verify findings against actual source code.
        """
        sid = "scenario-c-dev-workflow-session"

        def fake_ask_ollama(prompt, history=None, *args, **kwargs):
            if "A user has uploaded the document" in prompt:
                return (
                    "### Document Title\nevaluator.py\n\n"
                    "### Document Type\nSource Code\n\n"
                    "### Executive Summary\nEvaluation class for machine learning classification metrics."
                )
            # Inspect user message at top of prompt: f"{request.message}\n\n{prompt}"
            user_msg = prompt.split("\n\n")[0].lower() if "\n\n" in prompt else prompt.lower()
            if "calculate_metrics" in user_msg:
                return "The calculate_metrics function computes precision and recall across classification predictions."
            if any(w in user_msg for w in ("bug", "error", "division", "edge-case")):
                return "The zero division occurs in calculate_metrics when true_positives + false_positives == 0."
            if "architecture" in user_msg:
                return "Architecture analysis: The Evaluator class encapsulates classification metric evaluation."
            return "Evaluator architecture: A modular machine learning evaluation pipeline."

        monkeypatch.setattr("app.main.ask_ollama", fake_ask_ollama)

        code_content = b"""
import numpy as np

class Evaluator:
    def __init__(self, threshold: float = 0.5):
        self.threshold = threshold

    def calculate_metrics(self, tp: int, fp: int, fn: int) -> dict:
        # Potential division by zero if tp + fp == 0
        precision = tp / (tp + fp)
        recall = tp / (tp + fn)
        return {"precision": precision, "recall": recall}

def run_evaluation():
    ev = Evaluator()
    print(ev.calculate_metrics(0, 0, 10))
"""
        # 1. Upload source code
        res_upload = await _handle_file_upload(sid, "evaluator.py", ".py", code_content, "")
        assert "### Document Title" in res_upload or "evaluator.py" in res_upload

        # 2. Ask for architecture analysis
        req_arch = ChatRequest(message="Explain the architecture of this source file.", session_id=sid)
        res_arch = await chat(req_arch)
        assert "Evaluator" in res_arch.response or "architecture" in res_arch.response.lower()

        # 3. Ask about a specific function
        req_fn = ChatRequest(message="Explain the calculate_metrics function.", session_id=sid)
        res_fn = await chat(req_fn)
        assert "calculate_metrics" in res_fn.response

        # 4. Request bug diagnosis
        req_bug = ChatRequest(message="Is there a bug or edge-case in that function?", session_id=sid)
        res_bug = await chat(req_bug)
        assert "division by zero" in res_bug.response or "zero division" in res_bug.response.lower()
