"""
Phase 2: Project Path Normalization & Project Context Resolution Regression Tests
"""

import os
import pytest
from unittest.mock import patch, MagicMock

import project_memory as pm
from context_manager import ContextManager


class TestPhase2PathNormalization:
    def test_normalize_project_path_handles_slash_variants(self):
        p1 = pm.normalize_project_path(r"C:\Users\test\project")
        p2 = pm.normalize_project_path("C:/Users/test/project/")
        p3 = pm.normalize_project_path("c:/users/test/project")
        assert p1 is not None
        assert p2 is not None
        assert p3 is not None
        assert p1 == p2
        # On Windows, drive letter must be capitalized
        assert p1.startswith("C:")
        assert p3.startswith("C:")

    def test_normalize_project_path_handles_none_and_empty(self):
        assert pm.normalize_project_path(None) is None
        assert pm.normalize_project_path("") is None
        assert pm.normalize_project_path("   ") is None

    def test_normalize_project_path_preserves_distinct_paths(self):
        p_a = pm.normalize_project_path(r"C:\Users\test\proj_a")
        p_b = pm.normalize_project_path(r"C:\Users\test\proj_b")
        assert p_a != p_b

    def test_project_memory_retrieves_facts_across_path_formats(self, tmp_path, monkeypatch):
        db_file = str(tmp_path / "test_p2.db")
        monkeypatch.setattr(pm, "DB_PATH", db_file)
        pm.init_project_memory_db()

        # Upsert with forward slashes
        proj_dir = str(tmp_path / "my_app").replace("\\", "/")
        pm.upsert_project(proj_dir, name="MyApp", technologies=["Python", "FastAPI"])

        # Save fact with backward slashes and mixed case drive letter
        alt_path = proj_dir.replace("/", "\\")
        if len(alt_path) >= 2 and alt_path[1] == ":":
            alt_path = alt_path[0].lower() + alt_path[1:]
        pm.save_fact(alt_path, kind="decision", content="Use SQLite WAL mode")

        # Query with trailing slash
        query_path = proj_dir + "/"
        facts = pm.get_facts(query_path)
        assert len(facts) == 1
        assert facts[0]["content"] == "Use SQLite WAL mode"

        # Search facts
        results = pm.search_facts(alt_path, "SQLite")
        assert len(results) == 1
        assert results[0]["kind"] == "decision"

    def test_context_manager_subsystem_failure_isolation(self, tmp_path, monkeypatch):
        db_file = str(tmp_path / "test_p2_iso.db")
        monkeypatch.setattr(pm, "DB_PATH", db_file)
        pm.init_project_memory_db()

        proj_path = str(tmp_path / "iso_proj")
        pm.upsert_project(proj_path, name="IsoProj", technologies=["Rust"])
        pm.save_fact(proj_path, kind="known_issue", content="Borrow checker complaint")

        cm = ContextManager()
        cm.set_active_project(proj_path)

        # Mock awareness failure and history failure
        with patch("memory.get_history", side_effect=RuntimeError("db connection failed")):
            ctx = cm.gather(session_id="dummy_session")
            assert len(ctx.warnings) > 0
            assert any("db connection failed" in w for w in ctx.warnings)
            # Project context must still be gathered successfully
            assert ctx.active_project is not None
            assert ctx.active_project["name"] == "IsoProj"
            assert len(ctx.project_facts) == 1
            assert ctx.project_facts[0]["content"] == "Borrow checker complaint"
