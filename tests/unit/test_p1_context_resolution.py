"""
Tests for P1 Phase 4: Advanced Context & Reference Resolution.

Validates:
1. Multi-turn antecedent continuity across consecutive turns.
2. Strict preservation of non-referential questions.
3. Code and function resolution (AST / regex extraction).
4. Static analysis issue resolution.
5. Document context integration (sections, conclusion, previous docs).
6. Multi-turn comparisons and concise clarification on ambiguity.
7. Voice and WebSocket parity.
8. Expired context handling (honest low confidence, zero hallucination).
"""

import pytest
from app.core.reference_resolver import resolve, ResolvedReference


class TestP1ReferenceResolution:
    # ── 1. Non-Referential Message Preservation (Requirement 2) ──
    def test_non_referential_messages_preserved_strictly(self):
        queries = [
            "What is polymorphism in object-oriented programming?",
            "How do I reverse a linked list in Python?",
            "Hello, what can you do?",
            "Write a function to calculate Fibonacci numbers",
        ]
        for q in queries:
            res = resolve(q, [])
            assert res.was_referential is False
            assert res.confidence == 1.0
            assert res.resolved_message == q

    # ── 2. Multi-Turn Antecedent Continuity (Requirement 1 & 4.3) ──
    def test_multi_turn_continuity_database_selection(self):
        # Turn 1 & 2: Assistant provides 3 options
        history = [
            {"role": "user", "content": "What database should I use for a lightweight local tool?"},
            {
                "role": "assistant",
                "content": (
                    "Here are three solid database options:\n"
                    "1. Redis (in-memory key-value store)\n"
                    "2. SQLite (serverless, zero-configuration SQL database)\n"
                    "3. PostgreSQL (full relational database engine)"
                ),
            },
        ]

        # Turn 3: User picks "the second one"
        res_turn3 = resolve("Explain the second one.", history)
        assert res_turn3.was_referential is True
        assert res_turn3.confidence >= 0.9
        assert "SQLite" in res_turn3.resolved_message
        assert res_turn3.resolved_entity == "SQLite"

        # Turn 4: Assistant explains SQLite
        history.append({
            "role": "user",
            "content": "Explain the second one.",
            "metadata": {"resolved_entity": "SQLite"},
        })
        history.append({
            "role": "assistant",
            "content": (
                "SQLite is a C-language library that implements a small, fast, self-contained, "
                "high-reliability, full-featured, SQL database engine."
            ),
        })

        # Turn 5: User asks "Why is that better?"
        res_turn5 = resolve("Why is that better?", history)
        assert res_turn5.was_referential is True
        assert res_turn5.confidence >= 0.9
        assert "SQLite" in res_turn5.resolved_message
        assert res_turn5.resolved_entity == "SQLite"

    def test_multi_turn_continuity_make_it_faster(self):
        history = [
            {
                "role": "user",
                "content": "Explain Bubble Sort.",
                "metadata": {"resolved_entity": "Bubble Sort"},
            },
            {
                "role": "assistant",
                "content": "Bubble Sort has an O(n^2) worst-case time complexity.",
            },
        ]
        res = resolve("Make it faster", history)
        assert res.was_referential is True
        assert "Bubble Sort" in res.resolved_message
        assert res.resolved_entity == "Bubble Sort"

    # ── 3. Code & Function Resolution (Requirement 4.4 & 5) ──────
    def test_code_function_resolution_first_and_last(self):
        code_snippet = """
def load_config(path: str) -> dict:
    return {"path": path}

def transform_data(raw: list) -> list:
    return [x * 2 for x in raw]

def compute_metrics(data: list) -> float:
    return sum(data) / len(data)
"""
        history = [
            {"role": "user", "content": "Write some helper functions."},
            {"role": "assistant", "content": f"Here is the implementation:\n```python\n{code_snippet}\n```"},
        ]

        # 1. "Explain the last function" -> compute_metrics
        res_last = resolve("Explain the last function", history)
        assert res_last.was_referential is True
        assert res_last.confidence >= 0.9
        assert "compute_metrics" in res_last.resolved_entity
        assert "compute_metrics" in res_last.resolved_message

        # 2. "Explain the first function" -> load_config
        res_first = resolve("Explain the first function", history)
        assert res_first.was_referential is True
        assert "load_config" in res_first.resolved_entity

        # 3. "The code above"
        res_code = resolve("Can you improve the code above?", history)
        assert res_code.was_referential is True
        assert "def load_config" in res_code.resolved_message

    # ── 4. Static Analysis Issue References (Requirement 4.4 & 5) ─
    def test_issue_resolution_second_issue(self):
        history = [
            {"role": "user", "content": "Analyze data_pipeline.py"},
            {
                "role": "assistant",
                "content": (
                    "SUMMARY\nPython file, 45 lines.\n\n"
                    "ISSUES FOUND\n"
                    "- [Confirmed] 'os' imported but unused (line 2)\n"
                    "- [Confirmed] undefined name 'config_path' (line 18)\n"
                    "- [Warning] local variable 'temp' is assigned to but never used (line 30)"
                ),
            },
        ]
        res = resolve("Fix the second issue", history)
        assert res.was_referential is True
        assert res.confidence >= 0.9
        assert "undefined name 'config_path'" in res.resolved_entity
        assert "line 18" in res.resolved_message

    # ── 5. Document Context Integration (Requirement 4.5 & 4) ────
    def test_document_section_resolution(self):
        active_docs = [{
            "filename": "neural_compression.pdf",
            "chunks": [
                {"section_title": "Abstract", "text": "Paper abstract..."},
                {"section_title": "Model Architecture", "text": "Architecture details..."},
                {"section_title": "Experimental Evaluation", "text": "Evaluation metrics..."},
                {"section_title": "Conclusion", "text": "Conclusion summary..."},
            ],
        }]

        # "What does the second section say?" -> Model Architecture
        res_sec = resolve("What does the second section say?", [], active_documents=active_docs)
        assert res_sec.was_referential is True
        assert res_sec.confidence >= 0.9
        assert "Model Architecture" in res_sec.resolved_entity
        assert "neural_compression.pdf" in res_sec.resolved_message

        # "Explain the conclusion in simple terms" -> Conclusion
        res_concl = resolve("Explain the conclusion in simple terms", [], active_documents=active_docs)
        assert res_concl.was_referential is True
        assert "conclusion" in res_concl.resolved_entity.lower()
        assert "neural_compression.pdf" in res_concl.resolved_message

    def test_previous_document_reference(self):
        active_docs = [
            {"filename": "study_2024.pdf", "text": "Older paper..."},
            {"filename": "study_2025.pdf", "text": "Newer paper..."},
        ]
        res = resolve("How does this compare with the previous document?", [], active_documents=active_docs)
        assert res.was_referential is True
        assert "study_2024.pdf" in res.resolved_entity
        assert "study_2024.pdf" in res.resolved_message

    # ── 6. Comparisons & Ambiguity Handling (Requirement 4.6 & 2) ─
    def test_comparison_with_exactly_two_options(self):
        history = [
            {
                "role": "assistant",
                "content": (
                    "You have two viable strategies:\n"
                    "1. Monolithic architecture\n"
                    "2. Microservices architecture"
                ),
            },
        ]
        res = resolve("Compare those two", history)
        assert res.was_referential is True
        assert res.confidence >= 0.9
        assert "Monolithic architecture" in res.resolved_message
        assert "Microservices architecture" in res.resolved_message

    def test_ambiguous_comparison_generates_clarification_prompt(self):
        history = [
            {
                "role": "assistant",
                "content": (
                    "Available sorting algorithms:\n"
                    "1. Quick Sort\n"
                    "2. Merge Sort\n"
                    "3. Heap Sort\n"
                    "4. Radix Sort"
                ),
            },
        ]
        # User says "Compare those two" without saying which two
        res = resolve("Compare those two", history)
        assert res.was_referential is True
        assert res.confidence == 0.0  # Ambiguous
        assert res.clarification_prompt is not None
        assert "Quick Sort" in res.clarification_prompt
        assert "Merge Sort" in res.clarification_prompt

    # ── 7. Voice Command & Parity (Requirement 3) ───────────────
    def test_voice_command_run_previous_command(self):
        history = [
            {"role": "user", "content": "check current branch"},
            {"role": "assistant", "content": "Executed command: `git status -s`"},
        ]
        res = resolve("Run the previous command", history)
        assert res.was_referential is True
        assert res.confidence >= 0.9
        assert "git status -s" in res.resolved_message

    def test_voice_command_open_it(self):
        history = [
            {"role": "user", "content": "inspect app/main.py"},
            {"role": "assistant", "content": "File app/main.py looks ready."},
        ]
        res = resolve("Open it", history)
        assert res.was_referential is True
        assert "app/main.py" in res.resolved_message

    # ── 8. Expired Context / Zero Hallucination (Requirement 2) ──
    def test_expired_context_returns_low_confidence_without_guessing(self):
        res = resolve("Explain that other option", [])
        assert res.was_referential is True
        assert res.confidence == 0.0
        assert res.resolved_entity is None
        assert "No prior context" in res.notes[0]

    # ── 9. Chat Integration Tests (End-to-End Flow) ─────────────
    @pytest.mark.asyncio
    async def test_chat_integration_multi_turn_continuity(self, monkeypatch):
        from app.main import chat
        from app.pipeline import ChatRequest
        from app.memory import save_message

        mock_ask_calls = []

        def fake_ask_ollama(prompt, history=None, *args, **kwargs):
            mock_ask_calls.append(prompt)
            if "Why is SQLite better?" in prompt or "SQLite" in prompt:
                return "SQLite is better for local apps because it requires zero server setup."
            return "Here are options: 1. Redis 2. SQLite 3. PostgreSQL"

        monkeypatch.setattr("app.pipeline.ask_ollama", fake_ask_ollama)

        sid = "integration-multi-turn-session"
        # Seed assistant message with options
        save_message(
            sid,
            "assistant",
            "Here are three database options:\n1. Redis\n2. SQLite\n3. PostgreSQL",
        )

        # User asks: "Explain the second one."
        req1 = ChatRequest(message="Explain the second one.", session_id=sid)
        resp1 = await chat(req1)
        assert resp1.response is not None

        # User follows up: "Why is that better?"
        req2 = ChatRequest(message="Why is that better?", session_id=sid)
        resp2 = await chat(req2)
        assert "SQLite" in resp2.response

        # Check prompt sent to LLM for turn 2 contains SQLite
        assert any("SQLite" in p for p in mock_ask_calls)

    @pytest.mark.asyncio
    async def test_chat_integration_ambiguous_comparison_asks_clarification(self, monkeypatch):
        from app.main import chat
        from app.pipeline import ChatRequest
        from app.memory import save_message

        sid = "integration-ambiguous-session"
        save_message(
            sid,
            "assistant",
            "Available algorithms:\n1. Quick Sort\n2. Merge Sort\n3. Heap Sort\n4. Radix Sort",
        )

        req = ChatRequest(message="Compare those two", session_id=sid)
        resp = await chat(req)
        # Must return clarification question immediately without hallucinating
        assert ("Which options do you want to compare" in resp.response or "Which options would you like me to compare" in resp.response)
        assert "Quick Sort" in resp.response
        assert "Merge Sort" in resp.response
