"""
tests/golden/test_golden_suite.py - Golden Characterization Test Suite.

Executes all characterization cases in tests/golden/cases/*.json against the
pipeline/endpoints using the deterministic harness in tests/golden/harness.py.

Guarantees regression protection during C2 handler refactoring:
- 100% deterministic (no GPU, no live model, no network).
- Zero flakiness.
- Fails with a clear diff identifying the exact field that changed.
"""

import json
from pathlib import Path
from typing import Dict, Any, List
import pytest

from tests.golden.harness import execute_case

CASES_DIR = Path(__file__).resolve().parent / "cases"


@pytest.fixture(scope="module", autouse=True)
def _reset_response_catalogue_rotation():
    """Isolate golden response-variant rotation from prior tests in the same Python process."""
    from app.ai import responses
    responses._last_used_indices.clear()
    yield
    responses._last_used_indices.clear()


def load_all_cases() -> List[Dict[str, Any]]:
    """Load all JSON test cases across all categories."""
    cases = []
    case_files = sorted(CASES_DIR.glob("*.json"))
    for cf in case_files:
        with open(cf, "r", encoding="utf-8") as f:
            file_cases = json.load(f)
            cases.extend(file_cases)
    return cases


ALL_CASES = load_all_cases()


def case_id_fn(case: Dict[str, Any]) -> str:
    """Format test ID as [category::case_id]."""
    return f"{case.get('category', 'unknown')}::{case.get('id', 'case')}"


@pytest.mark.parametrize("case", ALL_CASES, ids=case_id_fn)
def test_golden_case(case: Dict[str, Any]):
    """Execute a single golden case and assert exact match with recorded snapshot."""
    expected = case.get("expected", {})
    observed = execute_case(case)

    # Check for discrepancies
    diffs = []
    for key, exp_val in expected.items():
        obs_val = observed.get(key)
        if obs_val != exp_val:
            diffs.append(
                f"Field '{key}' mismatch:\n"
                f"  Expected: {exp_val!r}\n"
                f"  Observed: {obs_val!r}"
            )

    if diffs:
        prompt_desc = case.get("prompt") or f"{case.get('method', 'GET')} {case.get('path')}"
        failure_msg = (
            f"\nGolden characterization test failed for {case.get('id')} ({case.get('category')}):\n"
            f"Input: {prompt_desc!r}\n"
            + "\n".join(diffs)
            + "\n\nNOTE: Do NOT edit the golden file to make this test pass. "
            "Verify whether the refactoring introduced an unintended regression."
        )
        pytest.fail(failure_msg)
