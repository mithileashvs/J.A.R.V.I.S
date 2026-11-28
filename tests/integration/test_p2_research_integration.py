import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

from app.main import app
from app.tools.research_engine import research_engine, ResearchReport, ResearchSource, ResearchMode


@pytest.fixture
def test_client():
    return TestClient(app)


def test_research_chat_flow_and_report_download(test_client):
    session_id = "test_research_integration_session"
    
    mock_search = [
        {"title": "Perovskite Solar Cells in 2026", "link": "https://example.com/perovskite", "snippet": "Efficiency hit 34% in tandem configuration."}
    ]

    with patch("app.tools.research_engine._search_ddg_html", return_value=mock_search), \
         patch("app.tools.research_engine._search_wikipedia", return_value=[]), \
         patch("app.tools.research_engine.fetch_page_content", return_value=("Tandem perovskite-silicon cells demonstrated 34.2% operational efficiency.", "2026-03-15", "fetched")), \
         patch("app.main.ask_ollama", return_value="### Executive Summary\nPerovskite solar cells demonstrate high tandem efficiency.\n\n### Key Findings\n- Tandem cells achieved 34.2% efficiency [1].\n- Operational lifespan reached 25 years equivalent [1].\n\n### Detailed Analysis\nAnalysis of the degradation mechanisms and moisture resistance coatings."):

        # 1. First turn: initial research query
        resp = test_client.post(
            "/chat",
            json={
                "message": "Research the latest advances in perovskite solar cells",
                "session_id": session_id,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "Research Briefing:" in data["response"]
        assert "Key Findings" in data["response"]
        assert "34.2% efficiency" in data["response"]

        # 2. Verify report download endpoint
        report_resp = test_client.get(f"/sessions/{session_id}/research/report")
        assert report_resp.status_code == 200
        assert report_resp.headers["content-type"].startswith("text/markdown")
        assert "Perovskite" in report_resp.text
        assert "34.2% efficiency" in report_resp.text

        # 3. Second turn: follow-up on finding 1
        resp_fup = test_client.post(
            "/chat",
            json={
                "message": "Explain the first finding",
                "session_id": session_id,
            },
        )
        assert resp_fup.status_code == 200
        data_fup = resp_fup.json()
        assert "Finding 1 Deep-Dive" in data_fup["response"]
        assert "Tandem cells achieved 34.2% efficiency" in data_fup["response"]

        # 4. Unknown session 404 test
        unknown_resp = test_client.get("/sessions/nonexistent_session_99999/research/report")
        assert unknown_resp.status_code == 404
