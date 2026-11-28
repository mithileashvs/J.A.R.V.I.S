"""
Unit & Integration Tests for Phase 4 Task 2:
Persist Documents and Attachments, FTS5 chunk search, Upload Validation, Storage Quotas.
"""

import base64
import os
import shutil
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest
from app.memory import document_store
from app.pipeline import (
    _attachments_lock,
    _remember_attachment,
    _recall_attachment,
    _recall_documents,
    _session_attachments,
    run_turn,
    ChatRequest,
)
from app.tools.document_intelligence import validate_upload, sanitize_filename


def test_upload_validation_hostile_and_magic_bytes():
    """Test rejection of executables, archives, fake PDFs, and null bytes."""
    # 1. Prohibited extensions (.exe, .zip)
    valid, clean_name, kind, reason = validate_upload("malicious.exe", b"MZ\x90\x00safe_looking_data")
    assert not valid
    assert "Executable" in reason or "executable" in reason or "prohibited" in reason

    valid, clean_name, kind, reason = validate_upload("archive.zip", b"PK\x03\x04file_data")
    assert not valid
    assert "prohibited" in reason

    # 2. Fake PDF (invalid magic bytes)
    valid, clean_name, kind, reason = validate_upload("fake.pdf", b"NOT_A_REAL_PDF_HEADER")
    assert not valid
    assert "%PDF-" in reason or "PDF" in reason

    # 3. Valid PDF magic bytes
    valid, clean_name, kind, reason = validate_upload("doc.pdf", b"%PDF-1.4\nSome valid pdf stream content...")
    assert valid
    assert kind == "document"

    # 4. Text file with null bytes
    valid, clean_name, kind, reason = validate_upload("binary_masked.txt", b"Hello\x00world")
    assert not valid
    assert "binary" in reason or "null" in reason

    # 5. Overly large file (>25 MB)
    large_payload = b"A" * (26 * 1024 * 1024)
    valid, clean_name, kind, reason = validate_upload("huge.txt", large_payload)
    assert not valid
    assert "25 MB" in reason or "exceeds" in reason


def test_document_persistence_and_restart_recovery():
    """
    Test document upload -> restart (clear in-memory cache) ->
    recovery from document_store SQLite DB.
    """
    session_id = f"test_session_restart_{int(time.time() * 1000)}"
    doc_text = "Section 1: Architecture Overview.\nJ.A.R.V.I.S. uses FastAPI, SQLite FTS5, and local Ollama."
    
    # 1. Remember document (simulating upload)
    _remember_attachment(
        session_id=session_id,
        kind="document",
        filename="system_design.txt",
        text=doc_text,
        classification="Design Document",
    )

    # Verify in-memory exists
    assert _recall_attachment(session_id, "document") is not None

    # 2. SIMULATE RESTART: wipe the in-memory cache dictionary
    with _attachments_lock:
        _session_attachments.pop(session_id, None)

    # 3. Recall document after restart
    recovered = _recall_attachment(session_id, "document")
    assert recovered is not None
    assert recovered["filename"] == "system_design.txt"
    assert "FastAPI, SQLite FTS5" in recovered["text"]

    # Also verify _recall_documents returns it
    recovered_docs = _recall_documents(session_id)
    assert len(recovered_docs) >= 1
    assert recovered_docs[0]["filename"] == "system_design.txt"


def test_fts5_chunk_search():
    """Test BM25 chunk retrieval for stored document."""
    session_id = f"test_session_fts_{int(time.time() * 1000)}"
    doc_id = document_store.save_document(
        session_id=session_id,
        filename="project_plan.txt",
        text="Full document text",
        chunks=[
            {"chunk_index": 0, "section_title": "Budget", "text": "The project budget is capped at ten thousand dollars."},
            {"chunk_index": 1, "section_title": "Timeline", "text": "Milestone one completes in November with final delivery in December."},
            {"chunk_index": 2, "section_title": "Security", "text": "All endpoints must enforce token authentication and local subnet filtering."},
        ],
    )

    # Search for budget
    results_budget = document_store.search_document_chunks_fts(doc_id, "What is the project budget?")
    assert len(results_budget) > 0
    assert "ten thousand dollars" in results_budget[0].text

    # Search for security
    results_sec = document_store.search_document_chunks_fts(doc_id, "How is authentication handled?")
    assert len(results_sec) > 0
    assert "token authentication" in results_sec[0].text


@pytest.mark.asyncio
async def test_image_follow_up_after_restart():
    """
    Test image upload -> restart (clear in-memory cache) ->
    follow-up question triggers ask_ollama_vision with identical base64 image data.
    """
    session_id = f"test_session_img_restart_{int(time.time() * 1000)}"
    # 1x1 transparent PNG bytes
    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
    expected_b64 = base64.b64encode(png_bytes).decode("ascii")

    # Save via _remember_attachment
    _remember_attachment(
        session_id=session_id,
        kind="image",
        filename="chart.png",
        base64_data=expected_b64,
        media_type="image/png",
    )

    # SIMULATE RESTART: wipe in-memory cache
    with _attachments_lock:
        _session_attachments.pop(session_id, None)

    # Now ask follow up about the image
    with patch("app.pipeline.ask_ollama_vision") as mock_vision:
        mock_vision.return_value = "The image shows a blank chart."

        req = ChatRequest(message="What is shown in this image?", session_id=session_id)
        result = await run_turn(req)

        assert mock_vision.called
        args, kwargs = mock_vision.call_args
        # args[1] is the list of images_b64 passed to ask_ollama_vision
        images_b64 = args[1]
        assert len(images_b64) == 1
        assert images_b64[0] == expected_b64
        assert "blank chart" in result.response


def test_attachment_storage_quota_pruning():
    """Test that prune_attachment_storage enforces LRU quota."""
    temp_dir = tempfile.mkdtemp()
    try:
        with patch("app.memory.document_store.get_attachments_dir", return_value=temp_dir):
            sess_dir = os.path.join(temp_dir, "test_sess")
            os.makedirs(sess_dir, exist_ok=True)

            # Create 3 files of 100 KB each with staggered mtimes
            f1 = os.path.join(sess_dir, "f1.bin")
            f2 = os.path.join(sess_dir, "f2.bin")
            f3 = os.path.join(sess_dir, "f3.bin")

            with open(f1, "wb") as f:
                f.write(b"A" * 100_000)
            with open(f2, "wb") as f:
                f.write(b"B" * 100_000)
            with open(f3, "wb") as f:
                f.write(b"C" * 100_000)

            os.utime(f1, (time.time() - 300, time.time() - 300))
            os.utime(f2, (time.time() - 200, time.time() - 200))
            os.utime(f3, (time.time() - 100, time.time() - 100))

            # Prune with quota = 150 KB
            document_store.prune_attachment_storage(max_total_bytes=150_000)

            # Oldest file (f1) should be removed
            assert not os.path.exists(f1)
            # Newer files should be kept
            assert os.path.exists(f3)
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
