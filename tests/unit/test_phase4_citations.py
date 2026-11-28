"""
tests/unit/test_phase4_citations.py - Unit tests for enforced research citations (Phase 4 Task 5).
"""

import pytest
from unittest.mock import patch, MagicMock

from app.tools.research_engine import (
    ResearchEngine,
    ResearchSource,
    ResearchReport,
    ResearchMode,
    verify_quote,
    parse_findings_and_evidence,
    verify_findings_against_sources,
)


def test_verify_quote_exact_and_difflib():
    source_text = (
        "Superconducting circuits maintain quantum coherence at millikelvin temperatures, "
        "enabling scalable multi-qubit gate operations."
    )

    # 1. Exact substring
    q1 = "maintain quantum coherence at millikelvin temperatures"
    assert verify_quote(q1, source_text) is True

    # 2. Minor differences / normalized punctuation (difflib ratio >= 0.9)
    q2 = "Superconducting circuits maintain quantum coherence at millikelvin temperature"
    assert verify_quote(q2, source_text, threshold=0.9) is True

    # 3. Fabricated / irrelevant quote
    q3 = "Trapped ion systems achieve coherence at room temperature"
    assert verify_quote(q3, source_text) is False


def test_citation_supported():
    sources = [
        ResearchSource(
            id=1,
            title="Quantum Superconducting Review",
            url="https://example.com/quantum",
            snippet="Overview of superconducting qubits.",
            content="Superconducting circuits maintain quantum coherence at millikelvin temperatures.",
            retrieval_status="fetched",
        )
    ]
    sources_by_id = {1: sources[0]}

    raw_findings = [
        "- Superconducting circuits maintain coherence at low temperatures [1].",
        '  Evidence [1]: "Superconducting circuits maintain quantum coherence at millikelvin temperatures."',
    ]

    parsed, global_quotes = parse_findings_and_evidence(raw_findings)
    assert len(parsed) == 1
    assert parsed[0]["citations"] == [1]

    verified, supp, total, rate, unv = verify_findings_against_sources(parsed, sources_by_id, global_quotes)
    assert supp == 1
    assert total == 1
    assert rate == 1.0
    assert len(unv) == 0
    assert "[unverified]" not in verified[0]


def test_citation_partially_supported():
    sources = [
        ResearchSource(
            id=1,
            title="FastAPI Docs",
            url="https://example.com/fastapi",
            snippet="FastAPI framework overview.",
            content="FastAPI is a modern, fast web framework for building APIs with Python.",
            retrieval_status="fetched",
        ),
        ResearchSource(
            id=2,
            title="PostgreSQL Features",
            url="https://example.com/postgres",
            snippet="PostgreSQL relational database.",
            content="PostgreSQL is a powerful, open source object-relational database system.",
            retrieval_status="fetched",
        ),
    ]
    sources_by_id = {1: sources[0], 2: sources[1]}

    raw_findings = [
        "- FastAPI is optimized for Python API development [1].",
        '  Evidence [1]: "fast web framework for building APIs with Python"',
        "- PostgreSQL provides in-memory redis-compatible caching [2].",
        '  Evidence [2]: "in-memory redis-compatible caching by default"',
    ]

    parsed, global_quotes = parse_findings_and_evidence(raw_findings)
    assert len(parsed) == 2

    verified, supp, total, rate, unv = verify_findings_against_sources(parsed, sources_by_id, global_quotes)
    assert supp == 1
    assert total == 2
    assert rate == 0.5
    assert len(unv) == 1
    assert "[unverified]" not in verified[0]
    assert "[unverified]" in verified[1]


def test_citation_fabricated_quote():
    sources = [
        ResearchSource(
            id=1,
            title="SQLite Architecture",
            url="https://example.com/sqlite",
            snippet="SQLite database engine.",
            content="SQLite is a C-language library that implements a small, fast, self-contained SQL database engine.",
            retrieval_status="fetched",
        )
    ]
    sources_by_id = {1: sources[0]}

    raw_findings = [
        "- SQLite is a distributed enterprise cloud data warehouse [1].",
        '  Evidence [1]: "distributed enterprise cloud data warehouse with sharding"',
    ]

    parsed, global_quotes = parse_findings_and_evidence(raw_findings)
    verified, supp, total, rate, unv = verify_findings_against_sources(parsed, sources_by_id, global_quotes)

    assert supp == 0
    assert total == 1
    assert rate == 0.0
    assert len(unv) == 1
    assert "[unverified]" in verified[0]


def test_citation_wrong_source_number():
    sources = [
        ResearchSource(
            id=1,
            title="Source One",
            url="https://example.com/one",
            content="Alpha beta gamma delta epsilon.",
            retrieval_status="fetched",
        )
    ]
    sources_by_id = {1: sources[0]}

    # 1. Non-existent source number [99]
    raw_findings_1 = [
        "- Finding citing missing source [99].",
        '  Evidence [99]: "Alpha beta gamma"',
    ]
    parsed_1, g_1 = parse_findings_and_evidence(raw_findings_1)
    verified_1, supp_1, total_1, rate_1, unv_1 = verify_findings_against_sources(parsed_1, sources_by_id, g_1)
    assert supp_1 == 0
    assert "[unverified]" in verified_1[0]

    # 2. Citing Source 1, but quote text belongs to non-existent source or does not exist in Source 1
    raw_findings_2 = [
        "- Finding citing source 1 with mismatched quote [1].",
        '  Evidence [1]: "Zeta theta iota kappa lambda"',
    ]
    parsed_2, g_2 = parse_findings_and_evidence(raw_findings_2)
    verified_2, supp_2, total_2, rate_2, unv_2 = verify_findings_against_sources(parsed_2, sources_by_id, g_2)
    assert supp_2 == 0
    assert "[unverified]" in verified_2[0]


def test_citation_quote_over_25_words_unverified():
    long_quote = (
        "word " * 26
    ).strip()  # 26 words
    sources = [
        ResearchSource(
            id=1,
            title="Verbose Source",
            url="https://example.com/verbose",
            content=f"Intro {long_quote} Outro",
            retrieval_status="fetched",
        )
    ]
    sources_by_id = {1: sources[0]}

    raw_findings = [
        "- Finding citing a quote that exceeds 25 words [1].",
        f'  Evidence [1]: "{long_quote}"',
    ]

    parsed, g = parse_findings_and_evidence(raw_findings)
    verified, supp, total, rate, unv = verify_findings_against_sources(parsed, sources_by_id, g)
    assert supp == 0
    assert total == 1
    assert "[unverified]" in verified[0]


def test_sources_list_prunes_unfetched_urls():
    sources = [
        ResearchSource(id=1, title="Good", url="https://example.com/good", content="Content here", retrieval_status="fetched"),
        ResearchSource(id=2, title="Failed", url="https://example.com/fail", content="", snippet="", retrieval_status="failed"),
        ResearchSource(id=3, title="No URL", url="", content="Content", retrieval_status="fetched"),
    ]
    valid_sources = [
        s for s in sources
        if s.url and s.retrieval_status in ("fetched", "snippet_only") and (s.content or s.snippet)
    ]
    assert len(valid_sources) == 1
    assert valid_sources[0].id == 1


@pytest.mark.asyncio
async def test_regeneration_on_unsupported_claims():
    engine = ResearchEngine()
    engine._active_sessions.clear()

    mock_search = [
        {"title": "Rust Async Runtimes", "link": "https://example.com/rust", "snippet": "Tokio provides work-stealing multithreading."}
    ]

    call_count = 0

    def mock_llm(prompt: str) -> str:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            # First turn: returns hallucinated quote
            return (
                "### Executive Summary\nRust async runtimes comparison.\n\n"
                "### Key Findings\n- Tokio uses non-blocking scheduling [1].\n"
                '  Evidence [1]: "purely reactive zero cost green threads without kernel involvement"\n\n'
                "### Detailed Analysis\nDetails here."
            )
        else:
            # Second turn (regeneration): returns verbatim quote directly from source snippet
            return (
                "### Key Findings\n- Tokio utilizes work-stealing multithreading [1].\n"
                '  Evidence [1]: "Tokio provides work-stealing multithreading."\n'
            )

    with patch("app.tools.research_engine._search_ddg_html", return_value=mock_search), \
         patch("app.tools.research_engine._search_wikipedia", return_value=[]), \
         patch("app.tools.research_engine.fetch_page_content", return_value=("Tokio provides work-stealing multithreading across worker threads.", "2026-01-01", "fetched")):

        report = await engine.run_research(
            message="Investigate Tokio async scheduler",
            session_id="test_regen_sess",
            llm_fn=mock_llm,
        )

        assert call_count == 2  # Proves regeneration was invoked
        assert report.supported_claims == 1
        assert report.total_claims == 1
        assert report.verification_rate == 1.0
        assert "[unverified]" not in report.key_findings[0]
        assert "work-stealing" in report.key_findings[0]


def test_report_markdown_and_response_contain_verification_summary():
    report = ResearchReport(
        research_id="res_test_123",
        topic="Solid State Batteries",
        mode=ResearchMode.QUICK,
        question="What is the current state of solid state batteries?",
        executive_summary="Solid state batteries improve energy density.",
        key_findings=[
            "Cells achieve 500 Wh/kg [1].",
            "Costs remain 3x lithium ion [1] [unverified]",
        ],
        detailed_analysis="Analysis here.",
        conflicting_findings=[],
        sources=[
            ResearchSource(id=1, title="Battery Review", url="https://example.com/battery", snippet="Snippet", content="Content", retrieval_status="fetched")
        ],
        further_questions=[],
        created_at="2026-11-03T10:00:00Z",
        duration_ms=150.0,
        supported_claims=1,
        total_claims=2,
        verification_rate=0.5,
    )

    md = report.to_markdown()
    assert "1/2 claims verified (50%)" in md

    resp = report.to_response_text()
    assert "1/2 verified" in resp
