"""
tests/unit/test_persona_banned_phrases.py - Zero-tolerance assertion test for banned phrases.
Scans non-test source code (app/, frontend/, android_companion/lib/) to ensure zero occurrences of banned formal phrases and 'Sir'.
"""

import os
import re
from pathlib import Path
from scripts.persona_inventory import scan_inventory


def test_zero_banned_phrases_in_source_code():
    """Assert zero occurrences of banned phrases across app/, frontend/, and android_companion/lib/."""
    # Find repository root
    repo_root = Path(__file__).parent.parent.parent
    results = scan_inventory(root_dir=repo_root)

    if results:
        failures = "\n".join(
            f"  {r['file']}:{r['line']} [{r['phrase']}] -> {r['string_text']}"
            for r in results[:20]
        )
        assert False, f"Found {len(results)} banned phrase(s) in source code:\n{failures}"

    assert len(results) == 0


def test_no_production_reply_catalogue_entry_contains_banned_phrases():
    """
    Assert that zero entries in CATALOGUE in app.ai.responses contain banned phrases:
    (Good day, Systems are operational, How can I assist, At your service, Certainly, Sir, I'd be happy to help).
    """
    from app.ai.responses import CATALOGUE

    banned_phrases = [
        r"\bGood day\b",
        r"\bSystems are operational\b",
        r"\bHow can I assist\b",
        r"\bAt your service\b",
        r"\bCertainly\b",
        r"\bSir\b",
        r"\bI(?:'d| would) be happy to help\b",
    ]
    compiled = [re.compile(p, re.IGNORECASE) for p in banned_phrases]

    violations = []
    for key, variants in CATALOGUE.items():
        for variant in variants:
            for pattern in compiled:
                match = pattern.search(variant)
                if match:
                    violations.append((key, variant, match.group(0)))

    assert not violations, f"Banned phrase violations in response catalogue: {violations}"

