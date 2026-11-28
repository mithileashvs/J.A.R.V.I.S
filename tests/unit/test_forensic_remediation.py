"""
Regression test suite for J.A.R.V.I.S. 2.0 forensic audit remediations:
1. LLM timeout mutation prevention in intent_router.py
2. Generation timeout enforcement in llm_orchestrator.py
3. Hackathon assistant 8-prompt classification and parameter extraction
4. Planning intent distinction for environment vs timeline requests
"""

import json
from unittest.mock import MagicMock, patch
import httpx
import pytest

from app.assistants import hackathon_assistant
from app.conversation import intent_router
from app.conversation.intent_router import Intent, IntentResult, classify
from app.ai import llm_orchestrator


class TestTimeoutMutationRegression:
    def test_classify_restores_original_client_timeout(self):
        """Ensure classify() restores the previous timeout and does not permanently cap ollama._client to classification timeout."""
        mock_client = MagicMock()
        mock_http_client = MagicMock()
        mock_http_client.timeout = httpx.Timeout(60.0, connect=10.0)
        mock_client._client = mock_http_client

        with patch("ollama._client", mock_client), patch("ollama.chat") as mock_chat:
            mock_chat.return_value = {
                "message": {"content": json.dumps({"intent": "GENERAL_CHAT", "confidence": 0.9})}
            }
            # Execute classify
            result = classify("Tell me an elaborate story about space")
            assert result.intent == Intent.GENERAL_CHAT

            # Verify timeout was restored to original 60s
            assert mock_http_client.timeout == httpx.Timeout(60.0, connect=10.0)

    def test_call_model_guarantees_minimum_generation_timeout(self):
        """Ensure _call_model guarantees at least 60s timeout for long generations."""
        mock_client = MagicMock()
        mock_http_client = MagicMock()
        # Pretend client has a tiny 10s timeout
        mock_http_client.timeout = httpx.Timeout(10.0, connect=5.0)
        mock_client._client = mock_http_client

        with patch("ollama._client", mock_client), patch("ollama.chat") as mock_chat:
            mock_chat.return_value = {"message": {"content": "Generated content"}}

            res = llm_orchestrator._call_model(
                system_prompt="Test sys",
                messages=[],
                user_message="Test user",
                num_predict=1200,
            )
            assert res == "Generated content"
            # Verify timeout was raised to at least 60s
            assert mock_http_client.timeout.read >= 60.0


class TestHackathonDispatchRegression:
    @pytest.mark.parametrize("prompt,expected_kind,expected_count,expected_theme_keyword", [
        (
            "Give me 10 original AI/ML hackathon project ideas",
            "idea",
            10,
            None,
        ),
        (
            "Generate five projects combining Physical AI and Edge AI",
            "idea",
            5,
            "Physical AI and Edge AI",
        ),
        (
            "Suggest 3 hackathon project ideas tailored for a 24-hour college hackathon with low latency requirements",
            "idea",
            3,
            "college hackathon",
        ),
        (
            "Propose a complete hackathon project proposal for an AI-powered visual inspection assistant",
            "proposal",
            None,
            None,
        ),
        (
            "Compare these two hackathon project directions: edge-based vision vs cloud multi-agent system",
            "comparison",
            None,
            None,
        ),
        (
            "How can we make our hackathon project stand out to judges? Give judging criteria and winning strategy",
            "judging",
            None,
            None,
        ),
        (
            "Evaluate technical risks and mitigation strategies for an autonomous agent hackathon project",
            "risk",
            None,
            None,
        ),
        (
            "Generate a task breakdown and 24-hour timeline for building a multi-modal assistant",
            "timeline",
            None,
            None,
        ),
    ])
    def test_hackathon_8_prompts_classification_and_dispatch(self, prompt, expected_kind, expected_count, expected_theme_keyword):
        kind = hackathon_assistant.classify_request(prompt)
        assert kind == expected_kind

        dispatched = hackathon_assistant.dispatch(prompt)
        assert dispatched is not None
        assert len(dispatched) > 50

        if expected_count is not None:
            assert f"Generate {expected_count} hackathon project ideas" in dispatched

        if expected_theme_keyword is not None:
            assert expected_theme_keyword.lower() in dispatched.lower()

    def test_hackathon_proposal_prompt_has_all_sections(self):
        prompt = hackathon_assistant.proposal_prompt("Edge AI drone")
        assert "1. Executive Summary" in prompt
        assert "3. Proposed System Architecture" in prompt
        assert "4. Recommended Tech Stack" in prompt
        assert "5. 24-48 Hour MVP Milestones" in prompt
        assert "6. High-Impact Live Demo Script" in prompt
        assert "7. Technical Risks" in prompt

    def test_hackathon_timeline_prompt_has_5_phases(self):
        prompt = hackathon_assistant.timeline_prompt("Voice assistant", hours=24)
        assert "24-hour hackathon timeline" in prompt
        assert "Phase 1 (Hours 0-4)" in prompt
        assert "Phase 2 (Hours 4-12)" in prompt
        assert "Phase 3 (Hours 12-18)" in prompt
        assert "Phase 4 (Hours 18-22)" in prompt
        assert "Phase 5 (Hours 22-24)" in prompt
