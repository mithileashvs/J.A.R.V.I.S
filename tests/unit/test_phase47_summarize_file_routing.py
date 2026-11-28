"""
tests/unit/test_phase47_summarize_file_routing.py - Tests for file/document vs conceptual summarize routing.

Ensures:
1. Summarize/explain/review requests mentioning an uploaded file, pdf, document,
   attachment, or file path route to FILE_OPERATION (at least 10 phrasings).
2. Conceptual summarize/explain requests (no file) route to GENERAL_CHAT (at least 10 phrasings).
3. Live test: uploaded txt and pdf documents trigger the document pipeline when asked 'summarize this file'.
"""

import pytest
from app.conversation.intent_router import classify, Intent
from app.pipeline import ChatRequest
import app.pipeline as pipeline


FILE_DOCUMENT_PROBES = [
    "summarize this uploaded pdf",
    "can you summarize the attached document?",
    "give me a summary of this file",
    "explain this uploaded document in detail",
    "review the attached pdf",
    "analyze this document",
    "summarize notes.txt",
    "summarize C:/docs/report.pdf",
    "break down this attachment",
    "examine the uploaded spreadsheet",
    "summarize this pdf",
    "review this file",
    "read this attached document",
    "overview of this uploaded file",
]

CONCEPTUAL_SUMMARIZE_PROBES = [
    "Summarize the key architectural benefits of microservices",
    "summarize the French Revolution",
    "give me a summary of quantum mechanics",
    "briefly explain how DNS works",
    "summarize python async and await concepts",
    "overview of relational database indexing",
    "summarize the main differences between TCP and UDP",
    "can you explain how neural networks learn?",
    "summarize why clean architecture matters",
    "give me a summary of the theory of relativity",
    "summarize the solid design principles",
    "explain recursion in computer science",
]


@pytest.mark.parametrize("query", FILE_DOCUMENT_PROBES)
def test_file_document_queries_route_to_file_operation(query):
    """Requests mentioning an uploaded file, pdf, document, attachment, or path must route to FILE_OPERATION."""
    res = classify(query)
    assert res.intent == Intent.FILE_OPERATION, (
        f"Query '{query}' expected FILE_OPERATION, got {res.intent} (raw: {res.raw})"
    )


@pytest.mark.parametrize("query", CONCEPTUAL_SUMMARIZE_PROBES)
def test_conceptual_summaries_route_to_general_chat(query):
    """Conceptual summaries mentioning no files must route to GENERAL_CHAT."""
    res = classify(query)
    assert res.intent == Intent.GENERAL_CHAT, (
        f"Query '{query}' expected GENERAL_CHAT, got {res.intent} (raw: {res.raw})"
    )


@pytest.mark.asyncio
async def test_live_document_pipeline_used_for_uploaded_txt_and_pdf(monkeypatch):
    """Live test: uploading a txt and a pdf file, asking 'summarize this file' uses document pipeline."""
    session_id = "test_phase47_live_doc_session"

    # Seed mock document attachments into pipeline cache
    pipeline._remember_attachment(
        session_id=session_id,
        kind="document",
        filename="project_overview.txt",
        text="J.A.R.V.I.S. is an engineering AI assistant. It provides low-latency local execution.",
        classification="Text Document",
    )
    pipeline._remember_attachment(
        session_id=session_id,
        kind="document",
        filename="specs.pdf",
        text="RTX 4050 GPU has 6GB VRAM. Fast path execution provides sub-100ms response times.",
        classification="PDF Document",
    )

    doc_qa_called = False
    original_build_prompt = pipeline.document_intelligence.build_document_qa_prompt

    def _mock_build_qa_prompt(query, filename, classification, chunks):
        nonlocal doc_qa_called
        doc_qa_called = True
        return original_build_prompt(query, filename, classification, chunks)

    monkeypatch.setattr(pipeline.document_intelligence, "build_document_qa_prompt", _mock_build_qa_prompt)
    monkeypatch.setattr(pipeline, "ask_ollama", lambda prompt, hist, model, mem: "Summary of the document.")

    req = ChatRequest(
        message="summarize this file",
        session_id=session_id,
        skip_user_save=True,
    )
    res = await pipeline.run_turn(req, source="text")
    assert doc_qa_called is True, "Expected document pipeline QA prompt builder to be called for 'summarize this file'"
    assert "Summary of the document" in res.response
