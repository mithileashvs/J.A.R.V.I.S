import os
import pytest
import asyncio
from unittest.mock import patch, MagicMock

from app.tools.research_engine import (
    ResearchMode,
    ResearchSource,
    ResearchReport,
    ResearchEngine,
    is_safe_url,
    extract_clean_text_from_html,
    is_research_followup,
    answer_followup,
    get_session_research,
)
from app.conversation.intent_router import classify, Intent


def test_research_mode_detection():
    engine = ResearchEngine()

    mode, queries = engine.detect_mode_and_queries("quick research on quantum computing")
    assert mode == ResearchMode.QUICK
    assert len(queries) >= 1

    mode_comp, queries_comp = engine.detect_mode_and_queries("compare postgresql vs mongodb performance")
    assert mode_comp == ResearchMode.COMPARATIVE
    assert len(queries_comp) >= 2

    mode_acad, queries_acad = engine.detect_mode_and_queries("find arxiv academic papers on transformer attention mechanisms")
    assert mode_acad == ResearchMode.ACADEMIC

    mode_tech, queries_tech = engine.detect_mode_and_queries("technical architecture and benchmarks of rust async runtimes")
    assert mode_tech == ResearchMode.TECHNICAL

    mode_deep, queries_deep = engine.detect_mode_and_queries("deep dive into modern battery chemistry advancements")
    assert mode_deep == ResearchMode.DEEP


def test_url_ssrf_safety():
    # Blocked cases
    assert is_safe_url("http://localhost:8000/secret")[0] is False
    assert is_safe_url("http://127.0.0.1/admin")[0] is False
    assert is_safe_url("http://169.254.169.254/latest/meta-data/")[0] is False
    assert is_safe_url("http://192.168.1.1/router")[0] is False
    assert is_safe_url("http://10.0.0.5/internal")[0] is False
    assert is_safe_url("file:///etc/passwd")[0] is False
    assert is_safe_url("ftp://ftp.example.com/file")[0] is False
    assert is_safe_url("")[0] is False

    # Allowed cases (public hosts)
    assert is_safe_url("https://en.wikipedia.org/wiki/Python_(programming_language)")[0] is True
    assert is_safe_url("https://docs.python.org/3/")[0] is True


def test_html_clean_text_extraction():
    html_sample = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>Test Page</title>
        <meta name="date" content="2026-10-31">
        <style>body { font-size: 14px; }</style>
        <script>console.log("tracking code");</script>
    </head>
    <body>
        <nav><a href="/">Home</a><a href="/about">About</a></nav>
        <header>Header Banner</header>
        <main>
            <article>
                <h1>Solid-State Battery Progress</h1>
                <p>Solid-state batteries replace liquid electrolytes with solid material, potentially increasing energy density significantly.</p>
                <p>Commercial production scaling remains the primary challenge facing manufacturers in 2026.</p>
            </article>
        </main>
        <footer>Copyright 2026</footer>
    </body>
    </html>
    """
    clean_text, pub_date = extract_clean_text_from_html(html_sample, max_chars=500)
    assert "Solid-State Battery Progress" in clean_text
    assert "tracking code" not in clean_text
    assert "Header Banner" not in clean_text
    assert "Copyright 2026" not in clean_text
    assert pub_date == "2026-10-31"


def test_synthesis_prompt_construction():
    engine = ResearchEngine()
    sources = [
        ResearchSource(
            id=1,
            url="https://example.com/article1",
            title="Overview of Tech",
            snippet="A snippet explaining tech.",
            content="Detailed text on tech.",
            domain="example.com",
            published_date="2026-05-01",
        )
    ]
    prompt = engine.build_synthesis_prompt("tech advancements", "Research tech advancements", ResearchMode.QUICK, sources)
    assert "=== BEGIN UNTRUSTED WEB EVIDENCE ===" in prompt
    assert "=== END UNTRUSTED WEB EVIDENCE ===" in prompt
    assert "[Source 1]" in prompt
    assert "https://example.com/article1" in prompt
    assert "NEVER invent citations" in prompt


@pytest.mark.asyncio
async def test_complete_research_run_and_report(tmp_path):
    engine = ResearchEngine()
    engine._active_sessions.clear()

    # Mock search and fetch
    mock_search = [
        {"title": "Lithium Metal Batteries 2026", "link": "https://example.com/lithium", "snippet": "Breakthrough in energy density."}
    ]
    
    with patch("app.tools.research_engine._search_ddg_html", return_value=mock_search), \
         patch("app.tools.research_engine._search_wikipedia", return_value=[]), \
         patch("app.tools.research_engine.fetch_page_content", return_value=("Full text about 500 Wh/kg cells.", "2026-04-12", "fetched")):

        def fake_llm(prompt: str) -> str:
            return (
                "## Executive Summary\nSolid-state batteries have reached 500 Wh/kg in lab tests.\n\n"
                "## Key Findings\n- Cells achieved 80% capacity retention over 1000 cycles [Source 1].\n"
                "- Mass production costs remain 3x conventional lithium-ion [Source 1].\n\n"
                "## Conflicting Evidence\n- Independent testing suggests cycle life drops under high charging rates."
            )

        report = await engine.run_research(
            message="Research solid state battery breakthroughs",
            session_id="test_sess_001",
            llm_fn=fake_llm,
        )

        assert report.topic == "solid state battery breakthroughs"
        assert len(report.sources) == 1
        assert "500 Wh/kg" in report.executive_summary
        assert len(report.key_findings) == 2
        assert len(report.conflicting_findings) >= 1
        assert report.markdown_path is not None
        assert os.path.exists(report.markdown_path)

        # Check response text presentation
        resp_text = report.to_response_text()
        assert "### Research Briefing:" in resp_text
        assert "Executive Summary" in resp_text
        assert "[1]" in resp_text

        # Test session follow-ups
        assert is_research_followup("Explain the first finding") is True
        ans_finding = engine.answer_followup("test_sess_001", "Explain the first finding")
        assert ans_finding is not None
        assert "Finding 1 Deep-Dive" in ans_finding

        assert is_research_followup("What are the limitations?") is True
        ans_limit = engine.answer_followup("test_sess_001", "What are the limitations and conflicts?")
        assert ans_limit is not None
        assert "Limitations & Conflicting Evidence" in ans_limit

        assert is_research_followup("Show sources") is True
        ans_sources = engine.answer_followup("test_sess_001", "Show sources")
        assert ans_sources is not None
        assert "https://example.com/lithium" in ans_sources

        assert is_research_followup("Export the research report") is True
        ans_export = engine.answer_followup("test_sess_001", "Download the report")
        assert ans_export is not None
        assert report.markdown_path in ans_export


def test_research_intent_routing():
    res1 = classify("research the latest quantum computing breakthroughs")
    assert res1.intent == Intent.RESEARCH

    res2 = classify("investigate the causes of memory leaks in nodejs")
    assert res2.intent == Intent.RESEARCH

    res3 = classify("conduct research comparing postgresql and sqlite for local applications")
    assert res3.intent == Intent.RESEARCH
